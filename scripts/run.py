"""
Voice recognition service using Vosk STT and DIET NLU via MQTT.
Processes audio from ESP32 devices and publishes intents.
"""

import paho.mqtt.client as mqtt
import time
import json
import os
import dotenv
from typing import Optional
from homelai_rpi.config import Config, HomeAssistantConfig, logger
from homelai_rpi.text import clean_text
from homelai_rpi.entities import EntityCatalog
from homelai_rpi.grammar import build_grammar
from homelai_rpi.vosk.vosk_recognizer import VoskRecognizer
from homelai_rpi.diet.diet_client import DIETClient
from homelai_rpi.ha_api.ha_api import HomeAssistantManager

# Load environment variables from .env file (e.g. for Home Assistant credentials)
dotenv.load_dotenv()

# Initialize Home Assistant manager with configuration from environment variables
ha_config = HomeAssistantConfig()
ha_manager = HomeAssistantManager(ha_config)


class VoiceAssistant:
    """Main voice assistant coordinator."""
    
    def __init__(self, config: Config):
        self.config = config
        self.catalog = EntityCatalog(config.NAMES_PATH)
        self._sync_from_home_assistant()  # Load wake word and language from Home Assistant
        ha_ids = self._update_grammars()  # Ensure grammars are up to date with Home Assistant devices
        self.vosk = VoskRecognizer(config)
        self.nlu = DIETClient(config, self.catalog)
        # Only the zones/devices/modes that exist in Home Assistant are valid entities
        self.nlu.set_valid_entities(self.catalog.valid_entities(config.LANGUAGE, ha_ids))
        self.mqtt_client = self._setup_mqtt()

    @staticmethod
    def _read_helper(entity_id: str) -> str:
        """Read the state of an input_text helper, ignoring empty/unavailable values."""
        state = (ha_manager.get_entity_state(entity_id) or {}).get("state", "").strip()
        return "" if state.lower() in ("unknown", "unavailable") else state

    def _sync_from_home_assistant(self):
        """Load wake word and language from Home Assistant and update the config."""
        try:
            wake_word = clean_text(self._read_helper("input_text.wake_up_word")).lower()
            if wake_word:
                self.config.WAKE_WORD = wake_word
                logger.info(f"Wake word loaded from Home Assistant: {wake_word}")
            else:
                logger.info("input_text.wake_up_word is empty, keeping configured wake word")
        except Exception as e:
            logger.warning(f"Could not read input_text.wake_up_word from Home Assistant: {e}")

        try:
            language = self._read_helper("input_text.language")
            if language and self.config.set_language(language):
                logger.info(f"Language loaded from Home Assistant: {self.config.LANGUAGE}")
            elif not language:
                logger.info("input_text.language is empty, keeping configured language")
        except Exception as e:
            logger.warning(f"Could not read input_text.language from Home Assistant: {e}")

    @staticmethod
    def _entities_by_id(states: list, prefix: str) -> dict:
        """{id: friendly_name} of the entities whose entity_id starts with ``prefix``."""
        return {
            s["entity_id"][len(prefix):]: s.get("attributes", {}).get("friendly_name")
            for s in states if s.get("entity_id", "").startswith(prefix)
        }

    def _update_grammars(self) -> dict:
        """Update the grammars file of the current language with the devices from Home Assistant.

        The names come from the entity catalog (names.json) in the current language; the Home
        Assistant friendly name is only used for entities that are not in the catalog.

        Returns:
            {kind: ids} of the zones ('sala'), devices ('dispositivo') and modes ('modo') found
            in Home Assistant.
        """
        try:
            # Get all switches, covers and mode automations
            switches = ha_manager.get_switches(prefixes=["switch.light_", "switch.plug_"])
            covers = ha_manager.get_covers()
            modes = ha_manager.get_automations(prefix="automation.mode_")

            lights = self._entities_by_id(switches, "switch.light_")
            plugs = self._entities_by_id(switches, "switch.plug_")
            blinds = self._entities_by_id(covers, "cover.")
            mode_ids = self._entities_by_id(modes, "automation.mode_")

            def names_of(kind: str, entities: dict) -> list:
                lang = self.config.LANGUAGE
                return [n for key, friendly in entities.items() for n in self.catalog.names(kind, key, lang, friendly)]

            light_names = names_of("sala", lights)
            plug_names = names_of("dispositivo", plugs)
            cover_names = names_of("sala", blinds)

            # Intent patterns for the current language
            with open(self.config.GRAMMAR_TEMPLATES_PATH, "r", encoding="utf8") as f:
                templates = json.load(f)

            # Expand the templates with the names and the wake word
            grammars = build_grammar(
                templates,
                {"light": light_names, "plug": plug_names, "cover": cover_names},
                self.config.WAKE_WORD,
            )

            # Fixed default phrases of the language (optional), merged without duplicates
            if os.path.isfile(self.config.GRAMMARS_DEFAULT_PATH):
                with open(self.config.GRAMMARS_DEFAULT_PATH, "r", encoding="utf8") as f:
                    defaults = json.load(f)
                known = set(grammars)
                grammars.extend(d for d in defaults if d not in known)

            # Save to the grammars file of the current language
            os.makedirs(self.config.GRAMMARS_DIR, exist_ok=True)
            with open(self.config.GRAMMARS_PATH, "w", encoding="utf8") as f:
                json.dump(grammars, f, indent=2, ensure_ascii=False)

            logger.info(f"Updated {self.config.GRAMMARS_PATH} with {len(grammars)} entries")
            logger.debug(f"Lights: {light_names}")
            logger.debug(f"Plugs: {plug_names}")
            logger.debug(f"Covers: {cover_names}")

            return {
                "sala": set(lights) | set(blinds),
                "dispositivo": set(plugs),
                "modo": set(mode_ids),
            }

        except Exception as e:
            logger.error(f"Failed to update {self.config.GRAMMARS_PATH}: {e}")
            raise

    def _setup_mqtt(self) -> mqtt.Client:
        """Configure MQTT client."""
        client = mqtt.Client()
        client.on_message = self._on_message
        return client
    
    def _on_message(self, client, userdata, msg):
        """Handle incoming MQTT messages."""
        start_time = time.perf_counter()
        
        try:
            room = self._extract_room(msg.topic)
            text = self._process_audio(msg.payload)
            
            if not text:
                self._publish_error("No speech recognized")
                return
            
            command = self._validate_wake_word(text)
            if not command:
                return
            
            self._process_command(command, room, start_time)
            
        except Exception as e:
            logger.error(f"Error processing message: {e}")
            self._publish_error(f"Processing error: {str(e)}")
    
    def _extract_room(self, topic: str) -> str:
        """Extract room name from MQTT topic."""
        return topic.split("/")[-1]
    
    def _process_audio(self, audio_bytes: bytes) -> str:
        """Convert audio to text."""
        start = time.perf_counter()
        text = self.vosk.recognize(audio_bytes)
        duration = (time.perf_counter() - start) * 1000
        logger.info(f"STT completed in {duration:.2f} ms")
        return text
    
    def _validate_wake_word(self, text: str) -> Optional[str]:
        """Check for wake word and extract command."""
        words = text.split()
        
        if not words or words[0] != self.config.WAKE_WORD:
            logger.info("Wake word not detected")
            self._publish_error("Wake word not detected")
            return None
        
        command = " ".join(words[1:])
        if not command:
            logger.info("No command after wake word")
            self._publish_error("No command after wake word")
            return None
        
        logger.info(f"Command: {command}")
        return command
    
    def _process_command(self, command: str, room: str, start_time: float):
        """Process voice command with NLU."""
        start = time.perf_counter()
        intent, entity = self.nlu.parse(command)
        duration = (time.perf_counter() - start) * 1000
        logger.info(f"NLU processing completed in {duration:.2f} ms")
        
        if not intent:
            self._publish_error("No intent recognized")
            return
        
        payload = self._determine_payload(intent, entity, room) # Determine entity (room or device)
        if payload:
            if intent == "encender_luz":
                success = ha_manager.control_switch(payload, "on") # room, action
                if not success:
                    self._publish_error("Failed to control Home Assistant")
                    return
                logger.info(f"Published on with room '{payload}' to Home Assistant")
            elif intent == "apagar_luz":
                success = ha_manager.control_switch(payload, "off") # room, action
                if not success:
                    self._publish_error("Failed to control Home Assistant")
                    return
                logger.info(f"Published off with room '{payload}' to Home Assistant")
            elif intent == "activar_enchufe":
                success = ha_manager.control_switch(payload, "on") # device, action
                if not success:
                    self._publish_error("Failed to control Home Assistant")
                    return
                logger.info(f"Published on with dispositive '{payload}' to Home Assistant")
            elif intent == "desactivar_enchufe":
                success = ha_manager.control_switch(payload, "off") # device, action
                if not success:
                    self._publish_error("Failed to control Home Assistant")
                    return
                logger.info(f"Published off with dispositive '{payload}' to Home Assistant")
            elif intent == "subir_persiana":
                success = ha_manager.control_cover(payload, "raise")
                if not success:
                    self._publish_error("Failed to control Home Assistant")
                    return
                logger.info(f"Published raise with room '{payload}' to Home Assistant")
            elif intent == "bajar_persiana":
                success = ha_manager.control_cover(payload, "lower")
                if not success:
                    self._publish_error("Failed to control Home Assistant")
                    return
                logger.info(f"Published lower with room '{payload}' to Home Assistant")
            elif intent == "parar_persiana":
                success = ha_manager.control_cover(payload, "stop")
                if not success:
                    self._publish_error("Failed to control Home Assistant")
                    return
                logger.info(f"Published stop with room '{payload}' to Home Assistant")
            total_duration = (time.perf_counter() - start_time) * 1000
            logger.info(f"Total processing time: {total_duration:.2f} ms")
    
    def _determine_payload(self, intent: str, entity: Optional[str], room: str) -> Optional[str]:
        """Determine entity (room) based on intent and entity."""
        if entity and self.nlu.is_valid_entity(entity, room):
            return self.nlu.resolve_entity(entity)  # spoken name -> Home Assistant id
        elif self.nlu.is_room_intent(intent):
            return room
        else:
            logger.warning("No valid entity found")
            self._publish_error("No valid entity found")
            return None
    
    def _publish_error(self, message: str):
        """Publish error message to MQTT."""
        self.mqtt_client.publish(self.config.MQTT_ERROR_TOPIC, message)
        logger.error(message)
    
    def start(self):
        """Start the voice assistant service."""
        logger.info("Connecting to MQTT broker...")
        self.mqtt_client.connect(
            self.config.MQTT_BROKER,
            self.config.MQTT_PORT,
            self.config.MQTT_KEEPALIVE
        )
        
        self.mqtt_client.subscribe(self.config.MQTT_AUDIO_TOPIC)
        logger.info(f"Subscribed to {self.config.MQTT_AUDIO_TOPIC}")
        logger.info("Waiting for ESP32 messages...")
        
        self.mqtt_client.loop_forever()


def main():
    """Main entry point."""
    try:
        config = Config()
        assistant = VoiceAssistant(config)
        assistant.start()
    except KeyboardInterrupt:
        logger.info("Shutting down...")
    except Exception as e:
        logger.error(f"Fatal error: {e}")
        raise


if __name__ == "__main__":
    main()