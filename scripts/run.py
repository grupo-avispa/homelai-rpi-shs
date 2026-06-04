"""
Voice recognition service using Vosk STT and DIET NLU via MQTT.
Processes audio from ESP32 devices and publishes intents.
"""

import paho.mqtt.client as mqtt
import time
import json
import dotenv
from typing import Optional
from homelai_rpi.config import Config, HomeAssistantConfig, logger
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
        self._update_grammars()  # Ensure grammars are up to date with Home Assistant devices
        self.vosk = VoskRecognizer(config)
        self.nlu = DIETClient(config)
        self.mqtt_client = self._setup_mqtt()
        
    def _update_grammars(self):
        """Update grammars.json with dynamic friendly names from Home Assistant."""
        try:
            # Get all switches and covers
            switches = ha_manager.get_switches(prefixes=["switch.light_", "switch.plug_"])
            covers = ha_manager.get_covers()
            
            # Separate lights and plugs
            lights = [s for s in switches if s.get("entity_id", "").startswith("switch.light_")]
            plugs = [s for s in switches if s.get("entity_id", "").startswith("switch.plug_")]
            
            # Extract friendly names
            light_names = [s.get("attributes", {}).get("friendly_name", s.get("entity_id")) for s in lights]
            plug_names = [s.get("attributes", {}).get("friendly_name", s.get("entity_id")) for s in plugs]
            cover_names = [c.get("attributes", {}).get("friendly_name", c.get("entity_id")) for c in covers]
            
            # Define intent patterns for each device type
            light_intents = [
                "{{keyword}} enciende la luz del {name}",
                "{{keyword}} por favor enciende la luz del {name}",
                "{{keyword}} activa la luz del {name}",
                "{{keyword}} ilumina {name}",
                "{{keyword}} pon la luz del {name} en marcha",
                "{{keyword}} apaga la luz del {name}",
                "{{keyword}} por favor apaga la luz del {name}",
            ]
            
            plug_intents = [
                "{{keyword}} activa el enchufe del {name}",
                "{{keyword}} por favor activa el enchufe del {name}",
                "{{keyword}} apaga el enchufe del {name}",
                "{{keyword}} por favor apaga el enchufe del {name}",
                "{{keyword}} enciende {name}",
                "{{keyword}} apaga {name}",
                "{{keyword}} activa {name}",
            ]
            
            cover_intents = [
                "{{keyword}} sube la persiana del {name}",
                "{{keyword}} levanta la persiana del {name}",
                "{{keyword}} abre la persiana del {name}",
                "{{keyword}} por favor sube la persiana del {name}",
                "{{keyword}} baja la persiana del {name}",
                "{{keyword}} cierra la persiana del {name}",
                "{{keyword}} por favor baja la persiana del {name}",
            ]
            
            # Generate all grammar combinations
            grammars = []
            
            # Lights
            for name in light_names:
                for intent in light_intents:
                    grammars.append(intent.format(name=name))
            
            # Plugs
            for name in plug_names:
                for intent in plug_intents:
                    grammars.append(intent.format(name=name))
            
            # Covers
            for name in cover_names:
                for intent in cover_intents:
                    grammars.append(intent.format(name=name))
            
            # Add generic stop commands for covers
            grammars.extend([
                "{keyword} para",
                "{keyword} para la persiana",
                "{keyword} deten la persiana",
                "{keyword} detener la persiana",
                "{keyword} por favor para la persiana",
            ])
            
            # Replace {keyword} placeholder with actual wake word
            wake_word = self.config.WAKE_WORD
            grammars = [g.format(keyword=wake_word) for g in grammars]
            
            # Save to grammars.json
            with open(self.config.GRAMMARS_PATH, "w", encoding="utf8") as f:
                json.dump(grammars, f, indent=2, ensure_ascii=False)
            
            logger.info(f"Updated grammars.json with {len(grammars)} entries")
            logger.debug(f"Lights: {light_names}")
            logger.debug(f"Plugs: {plug_names}")
            logger.debug(f"Covers: {cover_names}")
            
        except Exception as e:
            logger.error(f"Failed to update grammars.json: {e}")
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
            return entity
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