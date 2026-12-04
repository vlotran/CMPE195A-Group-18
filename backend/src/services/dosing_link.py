"""MQTT link between the Pi backend and the ESP32 dosing board.

Mosquitto runs on the Pi. The ESP32 subscribes to hydro/dose/cmd and
publishes results on hydro/dose/event, its state on hydro/dose/status
(retained) and "online"/"offline" on hydro/dose/online (retained, with an
MQTT last will so the broker marks it offline if it drops).

paho-mqtt runs its own network thread; incoming messages are handed to the
asyncio loop with call_soon_threadsafe so the manager only ever runs on one
thread.
"""

import asyncio
import json
from typing import Callable, Optional

from backend.src.utils.logger import logger

T_CMD = "hydro/dose/cmd"
T_EVENT = "hydro/dose/event"
T_STATUS = "hydro/dose/status"
T_ONLINE = "hydro/dose/online"


class DosingLink:
    """What the manager needs from a link. Tests use a fake with the same shape."""

    online: bool = False
    status: Optional[dict] = None

    def start(self, on_event: Callable[[dict], None]) -> None: ...
    def stop(self) -> None: ...
    def send(self, command: dict) -> bool: ...


class MqttDosingLink(DosingLink):
    def __init__(self, host: str, port: int, username: str = "", password: str = ""):
        self.host, self.port = host, port
        self.username, self.password = username, password
        self.online = False
        self.status: Optional[dict] = None
        self._client = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._on_event: Optional[Callable[[dict], None]] = None
        self._connected = False

    def start(self, on_event: Callable[[dict], None]) -> None:
        import paho.mqtt.client as mqtt  # Pi only; imported here so tests don't need it

        self._loop = asyncio.get_running_loop()
        self._on_event = on_event
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="hydro-backend",
        )
        if self.username:
            client.username_pw_set(self.username, self.password)
        client.on_connect = self._handle_connect
        client.on_disconnect = self._handle_disconnect
        client.on_message = self._handle_message
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        client.connect_async(self.host, self.port, keepalive=30)
        client.loop_start()
        self._client = client
        logger.info(f"Dosing: connecting to MQTT broker at {self.host}:{self.port}")

    def stop(self) -> None:
        if self._client is not None:
            self._client.loop_stop()
            self._client.disconnect()
            self._client = None
        self._connected = False
        self.online = False

    def send(self, command: dict) -> bool:
        if self._client is None or not self._connected:
            return False
        info = self._client.publish(T_CMD, json.dumps(command), qos=1)
        return info.rc == 0

    # paho callbacks (network thread) -----------------------------------
    def _handle_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            logger.error(f"Dosing: MQTT connection refused ({reason_code})")
            return
        self._connected = True
        client.subscribe([(T_EVENT, 1), (T_STATUS, 1), (T_ONLINE, 1)])
        logger.info("Dosing: connected to MQTT broker")

    def _handle_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self._connected = False
        self._call(self._set_online, False)
        logger.warning(f"Dosing: MQTT disconnected ({reason_code})")

    def _handle_message(self, client, userdata, message):
        payload = message.payload.decode("utf-8", errors="replace")
        if message.topic == T_ONLINE:
            self._call(self._set_online, payload.strip() == "online")
            return
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            logger.warning(f"Dosing: unreadable message on {message.topic}: {payload[:100]}")
            return
        if message.topic == T_STATUS:
            self._call(self._set_status, data)
        elif message.topic == T_EVENT and self._on_event is not None:
            self._call(self._on_event, data)

    # asyncio thread ----------------------------------------------------
    def _call(self, fn, *args):
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(fn, *args)

    def _set_online(self, online: bool):
        if online != self.online:
            logger.info(f"Dosing board is {'online' if online else 'OFFLINE'}")
        self.online = online

    def _set_status(self, data: dict):
        self.status = data
