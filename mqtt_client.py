import asyncio
import json
import os
import threading
import paho.mqtt.client as mqtt
from typing import Callable

# ─── Broker Configuration ─────────────────────────────────────────────────────
# Reads from environment variables so credentials are never hardcoded.
# For local development, set these in your terminal before running uvicorn.
# For Railway deployment, set these in the Railway Variables tab.

BROKER_HOST = os.getenv("MQTT_HOST", "localhost")
BROKER_PORT  = int(os.getenv("MQTT_PORT", "1883"))
BROKER_USER  = os.getenv("MQTT_USER", "")
BROKER_PASS  = os.getenv("MQTT_PASS", "")
USE_TLS      = os.getenv("MQTT_TLS", "false").lower() == "true"
TOPIC        = "breaker/sensors"


class MQTTClient:
    def __init__(self, on_message_callback: Callable):
        self.callback  = on_message_callback
        self.connected = False
        # Capture the running asyncio loop (e.g. FastAPI's main loop) so that
        # the MQTT background thread can safely hand off async work to it.
        try:
            self.main_loop = asyncio.get_event_loop()
        except RuntimeError:
            self.main_loop = None

        self.client = mqtt.Client(client_id="backend_subscriber")
        self.client.on_connect    = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message    = self._on_message

        # Attach credentials if provided (required for HiveMQ Cloud)
        if BROKER_USER and BROKER_PASS:
            self.client.username_pw_set(BROKER_USER, BROKER_PASS)

        # Enable TLS/SSL for HiveMQ Cloud (port 8883)
        if USE_TLS:
            self.client.tls_set()

    # ── Callbacks ─────────────────────────────────────────────────────────────

    def _on_connect(self, client, userdata, flags, rc):
        codes = {
            0: "Connected successfully",
            1: "Incorrect protocol version",
            2: "Invalid client identifier",
            3: "Server unavailable",
            4: "Bad username or password",
            5: "Not authorised",
        }
        if rc == 0:
            self.connected = True
            self.client.subscribe(TOPIC)
            print(f"[MQTT] {codes[0]} → subscribed to '{TOPIC}'")
            print(f"[MQTT] Broker: {BROKER_HOST}:{BROKER_PORT} | TLS: {USE_TLS}")
        else:
            reason = codes.get(rc, f"Unknown error (rc={rc})")
            print(f"[MQTT] Connection failed — {reason}")

    def _on_disconnect(self, client, userdata, rc):
        self.connected = False
        if rc != 0:
            print(f"[MQTT] Unexpected disconnection (rc={rc}). Will auto-reconnect...")

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
            if asyncio.iscoroutinefunction(self.callback):
                # self.callback is an async function (e.g. it broadcasts over
                # FastAPI's WebSocket). This MQTT message arrives on a
                # background thread that has no asyncio event loop of its
                # own, so we must schedule it onto the main loop instead of
                # calling it directly.
                if self.main_loop is not None:
                    asyncio.run_coroutine_threadsafe(self.callback(payload), self.main_loop)
                else:
                    print("[MQTT] No main event loop captured — dropping reading.")
            else:
                self.callback(payload)
        except json.JSONDecodeError as e:
            print(f"[MQTT] Bad JSON payload: {e}")
        except Exception as e:
            print(f"[MQTT] Message processing error: {e}")

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(self):
        try:
            self.client.connect(BROKER_HOST, BROKER_PORT, keepalive=60)
            thread = threading.Thread(target=self.client.loop_forever, daemon=True)
            thread.start()
            print(f"[MQTT] Subscriber thread started → {BROKER_HOST}:{BROKER_PORT}")
        except Exception as e:
            print(f"[MQTT] Could not connect to broker: {e}")
            print(f"[MQTT] Backend will run without live MQTT data.")
            print(f"[MQTT] Use POST /api/simulate to inject test readings manually.")

    def stop(self):
        self.client.disconnect()
        print("[MQTT] Disconnected.")