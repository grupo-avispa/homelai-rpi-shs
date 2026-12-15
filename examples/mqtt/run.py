"""
Example application: voice commands over MQTT, with Vosk STT and DIET NLU.
Processes audio from ESP32 devices, controls Home Assistant and tells the ear what to say (feedback).

It uses the same homelai_rpi library as the Wyoming server (homelai-wyoming-vosk); see README.md
in this folder.

Language: it is the one of Home Assistant's ``input_select.language``, read at startup AND whenever the language
topic receives a new value (a Home Assistant automation publishes it, see the README). Changing it reloads the
Vosk model and grammar, switches the language sent to DIET and tells the ears, so their spoken phrases follow.
"""

import paho.mqtt.client as mqtt
import time
import json
import os
import dotenv
from dataclasses import dataclass
from typing import Optional
from homelai_rpi.config import Config, HomeAssistantConfig, logger, normalize_language
from homelai_rpi.entities import EntityCatalog
from homelai_rpi.grammar import entity_ids, home_assistant_entities, language_phrases, load_json
from homelai_rpi.vosk.vosk_recognizer import VoskRecognizer
from homelai_rpi.diet.diet_client import DIETClient
from homelai_rpi.ha_api.ha_api import HomeAssistantManager
import feedback as fb

# Load environment variables from .env file (e.g. for Home Assistant credentials)
dotenv.load_dotenv()


@dataclass
class MqttAppConfig(Config):
    """Config plus the MQTT topics and the ear feedback of this example."""
    MQTT_BROKER: str = None  # env MQTT_BROKER, default "localhost"
    MQTT_PORT: int = None    # env MQTT_PORT, default 1883
    MQTT_KEEPALIVE: int = 60
    MQTT_AUDIO_TOPIC: str = "esp32/audio/#"
    MQTT_AUDIO_EXTRA_TOPICS: str = None  # env MQTT_AUDIO_EXTRA_TOPICS (comma separated), default "esp32/comando/#"
    MQTT_LANGUAGE_TOPIC: str = None      # env MQTT_LANGUAGE_TOPIC, default "homelai/config/language"
    MQTT_FEEDBACK_TOPIC: str = None      # env MQTT_FEEDBACK_TOPIC, default "esp32/config/{room}/audio"
    FEEDBACK_ROOMS: str = None           # env FEEDBACK_ROOMS (comma separated), default "salon"
    FEEDBACK_ENABLED: bool = None        # env FEEDBACK_ENABLED, default true
    MQTT_ERROR_TOPIC: str = "homelai/error"

    def __post_init__(self) -> None:
        """Resolve the MQTT settings from the environment at instantiation time (after load_dotenv)."""
        super().__post_init__()
        if self.MQTT_BROKER is None:
            self.MQTT_BROKER = os.getenv("MQTT_BROKER", "localhost")
        if self.MQTT_PORT is None:
            self.MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
        if self.MQTT_AUDIO_EXTRA_TOPICS is None:
            self.MQTT_AUDIO_EXTRA_TOPICS = os.getenv("MQTT_AUDIO_EXTRA_TOPICS", "esp32/comando/#")
        if self.MQTT_LANGUAGE_TOPIC is None:
            self.MQTT_LANGUAGE_TOPIC = os.getenv("MQTT_LANGUAGE_TOPIC", "homelai/config/language")
        if self.MQTT_FEEDBACK_TOPIC is None:
            self.MQTT_FEEDBACK_TOPIC = os.getenv("MQTT_FEEDBACK_TOPIC", "esp32/config/{room}/audio")
        if self.FEEDBACK_ROOMS is None:
            self.FEEDBACK_ROOMS = os.getenv("FEEDBACK_ROOMS", "salon")
        if self.FEEDBACK_ENABLED is None:
            self.FEEDBACK_ENABLED = os.getenv("FEEDBACK_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")

    @property
    def AUDIO_TOPICS(self) -> list:
        """Every topic the audio of the ears arrives on: the main one plus the extra ones."""
        extra = [t.strip() for t in (self.MQTT_AUDIO_EXTRA_TOPICS or "").split(",") if t.strip()]
        return [self.MQTT_AUDIO_TOPIC] + [t for t in extra if t != self.MQTT_AUDIO_TOPIC]


# Initialize Home Assistant manager with configuration from environment variables
ha_config = HomeAssistantConfig()
ha_manager = HomeAssistantManager(ha_config)


class VoiceAssistant:
    """Main voice assistant coordinator."""
    
    def __init__(self, config: MqttAppConfig):
        self.config = config
        self.catalog = EntityCatalog(config.NAMES_PATH)
        self._sync_from_home_assistant()  # Load language from Home Assistant
        ha_ids = self._update_grammars()  # Ensure grammars are up to date with Home Assistant devices
        self.vosk = VoskRecognizer(config)
        self.nlu = DIETClient(config, self.catalog)
        # Only the zones/devices/modes that exist in Home Assistant are valid entities
        self.nlu.set_valid_entities(self.catalog.valid_entities(config.LANGUAGE, ha_ids))
        self.mqtt_client = self._setup_mqtt()
        # What the ear says after a command, and the language it says it in
        self.feedback = fb.EarFeedback(
            publish=lambda topic, payload: self.mqtt_client.publish(topic, payload, qos=0, retain=False),
            topic_template=config.MQTT_FEEDBACK_TOPIC,
            language=lambda: self.config.LANGUAGE,
            rooms=fb.parse_rooms(config.FEEDBACK_ROOMS),
            enabled=config.FEEDBACK_ENABLED,
        )

    # Helpers that hold the language, in order: the selector of Home Assistant and the old free-text one
    LANGUAGE_HELPERS = ("input_select.language", "input_text.language")

    @staticmethod
    def _read_helper(entity_id: str) -> str:
        """Read the state of a helper, ignoring empty/unavailable values."""
        state = (ha_manager.get_entity_state(entity_id) or {}).get("state", "").strip()
        return "" if state.lower() in ("unknown", "unavailable") else state

    def _sync_from_home_assistant(self):
        """Load the language from Home Assistant (input_select.language, or input_text.language) and update the config."""
        for entity in self.LANGUAGE_HELPERS:
            try:
                language = self._read_helper(entity)
            except Exception as e:
                logger.warning(f"Could not read {entity} from Home Assistant: {e}")
                continue
            if not language:
                continue
            if self.config.set_language(language):
                logger.info(f"Language loaded from Home Assistant ({entity}): {self.config.LANGUAGE}")
            return
        logger.info("No language helper with a value in Home Assistant, keeping configured language")

    def _update_grammars(self) -> dict:
        """Update the grammars file of the current language with the devices from Home Assistant.

        The names come from the entity catalog (names.json) in the current language; the Home
        Assistant friendly name is only used for entities that are not in the catalog.

        Returns:
            {kind: ids} of the zones ('sala'), devices ('dispositivo') and modes ('modo') found
            in Home Assistant.
        """
        try:
            entities = home_assistant_entities(ha_manager.get_states())
            templates = load_json(self.config.GRAMMAR_TEMPLATES_PATH)
            # Fixed default phrases of the language (optional), merged without duplicates
            defaults = load_json(self.config.GRAMMARS_DEFAULT_PATH, default=[])
            grammars = language_phrases(self.config.LANGUAGE, entities, self.catalog, templates, defaults)

            # Save to the grammars file of the current language
            os.makedirs(self.config.GRAMMARS_DIR, exist_ok=True)
            with open(self.config.GRAMMARS_PATH, "w", encoding="utf8") as f:
                json.dump(grammars, f, indent=2, ensure_ascii=False)

            logger.info(f"Updated {self.config.GRAMMARS_PATH} with {len(grammars)} entries")
            logger.debug(f"Entities: {entities}")
            return entity_ids(entities)

        except Exception as e:
            logger.error(f"Failed to update {self.config.GRAMMARS_PATH}: {e}")
            raise

    def _setup_mqtt(self) -> mqtt.Client:
        """Configure MQTT client."""
        client = mqtt.Client()
        client.on_message = self._on_message
        client.on_connect = self._on_connect
        return client

    def _subscribe_all(self):
        """Audio of the ears and the language topic."""
        for topic in self.config.AUDIO_TOPICS:
            self.mqtt_client.subscribe(topic)
            logger.info(f"Subscribed to {topic}")
        self.mqtt_client.subscribe(self.config.MQTT_LANGUAGE_TOPIC)
        logger.info(f"Subscribed to {self.config.MQTT_LANGUAGE_TOPIC} (language)")

    def _on_connect(self, client, userdata, flags, rc):
        """(Re)subscribe on every connection: after a broker restart the subscriptions are lost."""
        if rc == 0:
            self._subscribe_all()
            told = self.feedback.announce_language()      # the ears (also one that restarted) learn the language
            if told:
                logger.info(f"Language '{self.config.LANGUAGE}' announced to: {', '.join(self.feedback.rooms)}")
        else:
            logger.error(f"MQTT connection refused (rc={rc})")

    # ── Language ────────────────────────────────────────────────────────────
    def _on_language_message(self, payload: bytes):
        """A new language arrives (Home Assistant automation): '{{ states("input_select.language") }}'."""
        value = payload.decode("utf8", "replace").strip()
        if not value:
            return
        code = normalize_language(value)
        if code is None:
            logger.warning(f"Unrecognized language '{value}' on {self.config.MQTT_LANGUAGE_TOPIC}")
            return
        if code == self.config.LANGUAGE:
            self.feedback.announce_language()    # nothing to reload; just keep the ears in sync
            return
        self._switch_language(value)

    def _switch_language(self, value: str):
        """Switch Vosk, the grammar and DIET to ``value`` and tell the ears. Keeps the old one if anything fails."""
        previous = self.config.LANGUAGE
        if not self.config.set_language(value):      # no Vosk model or templates: logs why, keeps the old one
            return
        try:
            ha_ids = self._update_grammars()
            vosk = VoskRecognizer(self.config)
            valid = self.catalog.valid_entities(self.config.LANGUAGE, ha_ids)
        except Exception as e:
            logger.error(f"Could not switch to '{self.config.LANGUAGE}': {e}; keeping '{previous}'")
            self.config.LANGUAGE = previous
            return
        self.vosk = vosk
        self.nlu.set_valid_entities(valid)
        logger.info(f"Language switched: {previous} -> {self.config.LANGUAGE} (Vosk, grammar, DIET)")
        self.feedback.announce_language()
    
    def _on_message(self, client, userdata, msg):
        """Handle incoming MQTT messages."""
        start_time = time.perf_counter()

        if msg.topic == self.config.MQTT_LANGUAGE_TOPIC:
            try:
                self._on_language_message(msg.payload)
            except Exception as e:
                logger.error(f"Error switching language: {e}")
            return

        room = self._extract_room(msg.topic)
        try:
            text = self._process_audio(msg.payload)

            if not text:
                self._publish_error("No speech recognized")
                self.feedback.event(room, fb.NOT_UNDERSTOOD)
                return

            logger.info(f"Command: {text}")
            self.feedback.event(room, self._process_command(text, room, start_time))

        except Exception as e:
            logger.error(f"Error processing message: {e}")
            self._publish_error(f"Processing error: {str(e)}")
            self.feedback.event(room, fb.ERROR)

    def _extract_room(self, topic: str) -> str:
        """Extract room name from MQTT topic."""
        room = topic.split("/")[-1]
        self.feedback.remember(room)    # that ear exists: it gets the language announcements too
        return room
    
    def _process_audio(self, audio_bytes: bytes) -> str:
        """Convert audio to text."""
        start = time.perf_counter()
        text = self.vosk.recognize(audio_bytes)
        duration = (time.perf_counter() - start) * 1000
        logger.info(f"STT completed in {duration:.2f} ms")
        return text
    
    def _process_command(self, command: str, room: str, start_time: float) -> str:
        """Process voice command with NLU. Returns the feedback event for the ear (hecho / no_entendido / no_he_podido)."""
        start = time.perf_counter()
        intent, entity = self.nlu.parse(command)
        duration = (time.perf_counter() - start) * 1000
        logger.info(f"NLU processing completed in {duration:.2f} ms")

        if not intent:
            self._publish_error("No intent recognized")
            return fb.NOT_UNDERSTOOD

        # A name was said but it is not a zone/device/mode of Home Assistant ("la luz de la cocina" without a kitchen):
        # do nothing. Falling back to the room of the ear would switch on a light that was not asked for.
        if entity and not self.nlu.is_valid_entity(entity, room):
            logger.warning(f"'{entity}' is not a zone, device or mode of Home Assistant: nothing done")
            self._publish_error(f"Unknown entity: {entity}")
            return fb.COULD_NOT

        payload = self._determine_payload(intent, entity, room)  # Determine entity (room or device)
        if not payload:
            return fb.NOT_UNDERSTOOD

        # intent -> (what to call, argument, what to log)
        actions = {
            "encender_luz": (ha_manager.control_switch, "on", "on with room"),
            "apagar_luz": (ha_manager.control_switch, "off", "off with room"),
            "activar_enchufe": (ha_manager.control_switch, "on", "on with dispositive"),
            "desactivar_enchufe": (ha_manager.control_switch, "off", "off with dispositive"),
            "subir_persiana": (ha_manager.control_cover, "raise", "raise with room"),
            "bajar_persiana": (ha_manager.control_cover, "lower", "lower with room"),
            "parar_persiana": (ha_manager.control_cover, "stop", "stop with room"),
        }
        action = actions.get(intent)
        if action is None:
            logger.warning(f"Intent '{intent}' has no action")
            return fb.NOT_UNDERSTOOD
        call, arg, what = action
        if not call(payload, arg):
            self._publish_error("Failed to control Home Assistant")
            return fb.COULD_NOT
        logger.info(f"Published {what} '{payload}' to Home Assistant")
        total_duration = (time.perf_counter() - start_time) * 1000
        logger.info(f"Total processing time: {total_duration:.2f} ms")
        return fb.DONE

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
        # Subscriptions and the language announcement are made in on_connect (also after a reconnection)
        logger.info("Waiting for ESP32 messages...")

        self.mqtt_client.loop_forever()


def main():
    """Main entry point."""
    try:
        config = MqttAppConfig()
        assistant = VoiceAssistant(config)
        assistant.start()
    except KeyboardInterrupt:
        logger.info("Shutting down...")
    except Exception as e:
        logger.error(f"Fatal error: {e}")
        raise


if __name__ == "__main__":
    main()