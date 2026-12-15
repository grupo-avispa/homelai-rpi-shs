"""
Home Assistant API Client and Manager
Provides integration for controlling Home Assistant entities
"""

import requests
from typing import Dict, List, Any, Optional
import logging

from ..config import HomeAssistantConfig

logger = logging.getLogger(__name__)


class HomeAssistantManager:
    """Home Assistant client for managing switches and automations"""
    
    def __init__(self, config: Optional[HomeAssistantConfig] = None):
        """
        Initialize the Home Assistant Manager
        
        Args:
            config: HomeAssistantConfig instance. If None, creates from environment variables
        """
        if config is None:
            config = HomeAssistantConfig()
        
        self.config = config
        self.base_url = config.url
        self.timeout = config.timeout

    @property
    def headers(self) -> Dict[str, str]:
        """Request headers, with the current token (a token file may be written or replaced later)."""
        return {
            "Authorization": f"Bearer {self.config.current_token()}",
            "Content-Type": "application/json",
        }
    
    def _make_request(self, endpoint: str, method: str = "GET") -> Dict[str, Any]:
        """
        Make a request to the Home Assistant API
        
        Args:
            endpoint: API endpoint (without base URL)
            method: HTTP method (GET, POST, etc.)
            
        Returns:
            Response JSON as dictionary
            
        Raises:
            requests.exceptions.RequestException: If request fails
        """
        url = f"{self.base_url}{endpoint}"
        
        try:
            response = requests.request(
                method=method,
                url=url,
                headers=self.headers,
                timeout=self.timeout
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.ConnectionError:
            raise ConnectionError(f"Failed to connect to Home Assistant at {self.base_url}")
        except requests.exceptions.HTTPError as e:
            if response.status_code == 401:
                raise PermissionError("Invalid or expired access token")
            raise
    
    def get_states(self) -> List[Dict[str, Any]]:
        """
        Get all entities and their current states
        
        Returns:
            List of state objects with entity information
        """
        return self._make_request("/api/states")
    
    def get_automations(self, prefix: str = None) -> List[Dict[str, Any]]:
        """
        Get automations filtered by entity ID prefix
        
        Args:
            prefix: Prefix to filter by (e.g., 'automation.mode_')
                   If None, returns all automations
        
        Returns:
            List of automation state objects
        """
        states = self._make_request("/api/states")
        # Filter for automation entities
        automations = [entity for entity in states if entity.get("entity_id", "").startswith("automation.")]
        
        # Further filter by prefix if provided
        if prefix:
            automations = [entity for entity in automations if entity.get("entity_id", "").startswith(prefix)]
        
        return automations
    
    def get_switches(self, prefixes: List[str] = None) -> List[Dict[str, Any]]:
        """
        Get switches filtered by entity ID prefixes
        
        Args:
            prefixes: List of prefixes to filter by (e.g., ['switch.light_', 'switch.plug_'])
                     If None, returns all switches
        
        Returns:
            List of switch state objects
        """
        states = self._make_request("/api/states")
        # Filter for switch entities
        switches = [entity for entity in states if entity.get("entity_id", "").startswith("switch.")]
        
        # Further filter by prefixes if provided
        if prefixes:
            filtered_switches = []
            for switch in switches:
                entity_id = switch.get("entity_id", "")
                # Check if switch matches any of the specified prefixes
                if any(entity_id.startswith(prefix) for prefix in prefixes):
                    filtered_switches.append(switch)
            return filtered_switches
        
        return switches
    
    def get_covers(self, prefix: str = None) -> List[Dict[str, Any]]:
        """
        Get covers (blinds, shutters, etc.) filtered by entity ID prefix.

        Args:
            prefix: Prefix to filter by (e.g., 'cover.blind_').
                If None, returns all covers.

        Returns:
            List of cover state objects.
        """
        states = self._make_request("/api/states")
        covers = [
            entity for entity in states
            if entity.get("entity_id", "").startswith("cover.")
        ]
        if prefix:
            covers = [
                entity for entity in covers
                if entity.get("entity_id", "").startswith(prefix)
            ]
        return covers

    def get_entity_state(self, entity_id: str) -> Dict[str, Any]:
        """
        Get the state of a specific entity
        
        Args:
            entity_id: Entity ID (e.g., 'light.living_room')
            
        Returns:
            State object for the entity
        """
        return self._make_request(f"/api/states/{entity_id}")
    
    def call_service(self, domain: str, service: str, service_data: Dict = None) -> List[Dict]:
        """
        Call a Home Assistant service
        
        Args:
            domain: Service domain (e.g., 'light')
            service: Service name (e.g., 'turn_on')
            service_data: Optional service data dictionary
            
        Returns:
            List of affected entities/state changes
        """
        endpoint = f"/api/services/{domain}/{service}"
        response = requests.post(
            f"{self.base_url}{endpoint}",
            headers=self.headers,
            json=service_data or {},
            timeout=self.timeout
        )
        response.raise_for_status()
        return response.json()
    
    def control_switch(self, name: str, action: str) -> bool:
        """
        Control a switch (turn on/off)
        
        Args:
            name: Switch name (room or device)
            action: Action to perform ('on' or 'off')
            
        Returns:
            True if successful, False otherwise
        """
        if action.lower() not in ['on', 'off']:
            print(f"Invalid action '{action}'. Use 'on' or 'off'")
            return False
        
        # Try both switch.light_ and switch.plug_ prefixes
        entity_ids = [f"switch.light_{name}", f"switch.plug_{name}"]
        service = "turn_on" if action.lower() == "on" else "turn_off"
        
        for entity_id in entity_ids:
            try:
                self.call_service(
                    domain="switch",
                    service=service,
                    service_data={"entity_id": entity_id}
                )
                print(f"Switch '{name}' turned {action.upper()}")
                return True
            except Exception:
                continue
        
        print(f"Could not find switch '{name}' (tried {', '.join(entity_ids)})")
        return False
    
    def activate_automation(self, mode: str, action: str) -> bool:
        """
        Control an automation
        
        Args:
            mode: Automation mode name
            action: Action to perform ('on', 'off', or 'trigger')
            
        Returns:
            True if successful, False otherwise
        """
        if action.lower() not in ['on', 'off', 'trigger']:
            print(f"Invalid action '{action}'. Use 'on', 'off', or 'trigger'")
            return False
        
        entity_id = f"automation.mode_{mode}"
        
        try:
            if action.lower() == 'trigger':
                self.call_service(
                    domain="automation",
                    service="trigger",
                    service_data={"entity_id": entity_id}
                )
                print(f"Automation mode '{mode}' triggered")
            else:
                service = "turn_on" if action.lower() == "on" else "turn_off"
                self.call_service(
                    domain="automation",
                    service=service,
                    service_data={"entity_id": entity_id}
                )
                print(f"Automation mode '{mode}' turned {action.upper()}")
            
            return True
        except Exception as e:
            print(f"Could not activate automation mode '{mode}': {e}")
            return False
    
    def control_cover(self, name: str, action: str) -> bool:
        """
        Control a cover (blinds, shutters, etc.)
        
        Args:
            name: Cover name or entity ID (room name)
            action: Action to perform ('raise', 'lower', or 'stop')
            
        Returns:
            True if successful, False otherwise
        """
        action_lower = action.lower()
        if action_lower not in ['raise', 'lower', 'stop']:
            print(f"Invalid action '{action}'. Use 'raise', 'lower', or 'stop'")
            return False
        
        # Support both plain name and full entity_id
        entity_id = name if name.startswith("cover.") else f"cover.{name}"
        
        # Map user-friendly actions to Home Assistant services
        action_map = {
            'raise': 'open_cover',
            'lower': 'close_cover',
            'stop': 'stop_cover'
        }
        service = action_map[action_lower]
        
        try:
            self.call_service(
                domain="cover",
                service=service,
                service_data={"entity_id": entity_id}
            )
            print(f"Cover '{name}' {action_lower}d")
            return True
        except Exception as e:
            print(f"Could not {action_lower} cover '{name}': {e}")
            return False