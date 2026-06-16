"""
serial_bridge.py
─────────────────────────────────────────────────────────────
Reads real sensor data from your Arduino via USB Serial port
and publishes it to MQTT so the dashboard receives live readings.

This script REPLACES fake_publisher.py when real hardware is connected.

Usage:
    1. Connect Arduino to laptop via USB
    2. Find your COM port in Arduino IDE (Tools → Port)
    3. Update SERIAL_PORT below
    4. Run: python serial_bridge.py

The Arduino already prints this to Serial:
    VOLTS:220.5V | AMPS:8.20A | TEMP:35.1C | STATUS: NORMAL

This script parses that line and publishes:
    {"voltage":220.5,"current":8.20,"temperature":35.1,"vibration":0}
"""

import re
import json
import time
import serial
import os
import paho.mqtt.client as mqtt

# ─── Serial Port Configuration ────────────────────────────
# Find your port in Arduino IDE under Tools → Port
# Windows example: "COM3", "COM4", "COM5"
# Mac/Linux example: "/dev/ttyUSB0" or "/dev/ttyACM0"
SERIAL_PORT = "COM6"        # ←YOUR PORT
BAUD_RATE   = 115200        # Must match Serial.begin(115200) in Arduino

# ─── MQTT Configuration ───────────────────────────────────
# Option 1: Local Mosquitto (if running backend locally)
# MQTT_HOST = "localhost"
# MQTT_PORT = 1883
# MQTT_USER = ""
# MQTT_PASS = ""
# USE_TLS   = False

# Option 2: HiveMQ Cloud (if backend is on Railway)
MQTT_HOST = os.getenv("MQTT_HOST", "885e4b31ce674b9f92dcc6d637e4d0b9.s1.eu.hivemq.cloud")
MQTT_PORT = int(os.getenv("MQTT_PORT", "8883"))
MQTT_USER = os.getenv("MQTT_USER", "Nehemiah")
MQTT_PASS = os.getenv("MQTT_PASS", "You4know")
USE_TLS   = True

MQTT_TOPIC = "breaker/sensors"


# ─── Parse Arduino Serial Line ────────────────────────────
def parse_arduino_line(line: str) -> dict | None:
    """
    Parses lines like:
        VOLTS:220.5V | AMPS:8.20A | TEMP:35.1C | STATUS: NORMAL

    Returns dict or None if line doesn't match.
    """
    try:
        # Extract voltage
        v_match = re.search(r'VOLTS:([\d.]+)V', line)
        # Extract current
        i_match = re.search(r'AMPS:([\d.]+)A', line)
        # Extract temperature
        t_match = re.search(r'TEMP:([\d.]+)C', line)

        if not (v_match and i_match and t_match):
            return None

        return {
            "voltage":     round(float(v_match.group(1)), 1),
            "current":     round(float(i_match.group(1)), 2),
            "temperature": round(float(t_match.group(1)), 1),
            "vibration":   0   # no vibration sensor on your hardware
        }
    except Exception:
        return None


# ─── MQTT Setup ───────────────────────────────────────────
def setup_mqtt() -> mqtt.Client:
    client = mqtt.Client(client_id="arduino_bridge")

    if MQTT_USER and MQTT_PASS:
        client.username_pw_set(MQTT_USER, MQTT_PASS)

    if USE_TLS:
        client.tls_set()

    def on_connect(c, userdata, flags, rc):
        if rc == 0:
            broker_type = "HiveMQ Cloud" if USE_TLS else "Local Mosquitto"
            print(f"[MQTT] Connected to {broker_type} ({MQTT_HOST}:{MQTT_PORT})")
        else:
            print(f"[MQTT] Connection failed rc={rc}")

    def on_disconnect(c, userdata, rc):
        if rc != 0:
            print(f"[MQTT] Disconnected unexpectedly. Reconnecting...")

    client.on_connect    = on_connect
    client.on_disconnect = on_disconnect

    try:
        client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
        client.loop_start()
        time.sleep(1)  # wait for connection
    except Exception as e:
        print(f"[MQTT] Could not connect: {e}")
        print("Check your MQTT credentials and internet connection.")

    return client


# ─── Main Bridge Loop ─────────────────────────────────────
def main():
    print("=" * 55)
    print("  Arduino → Dashboard Bridge")
    print("=" * 55)
    print(f"[SERIAL] Opening {SERIAL_PORT} at {BAUD_RATE} baud...")

    # Open serial port
    try:
        ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=2)
        time.sleep(2)  # wait for Arduino to reset after serial connect
        ser.flushInput()
        print(f"[SERIAL] Connected to Arduino on {SERIAL_PORT}")
    except serial.SerialException as e:
        print(f"[SERIAL] ERROR: {e}")
        print(f"\nTroubleshooting:")
        print(f"  1. Check Arduino is plugged in via USB")
        print(f"  2. Find correct port in Arduino IDE → Tools → Port")
        print(f"  3. Update SERIAL_PORT in this script")
        print(f"  4. Close Arduino IDE Serial Monitor (can't share port)")
        return

    # Connect to MQTT
    mqtt_client = setup_mqtt()

    print(f"[BRIDGE] Starting — reading from Arduino, publishing to dashboard")
    print(f"[BRIDGE] Press Ctrl+C to stop\n")

    reading_count = 0
    error_count   = 0

    try:
        while True:
            try:
                # Read one line from Arduino Serial
                raw = ser.readline().decode('utf-8', errors='ignore').strip()

                if not raw:
                    continue

                # Try to parse it
                data = parse_arduino_line(raw)

                if data:
                    payload = json.dumps(data)

                    # Publish to MQTT
                    if mqtt_client.is_connected():
                        mqtt_client.publish(MQTT_TOPIC, payload)

                    reading_count += 1
                    status_icon = "✓" if data["voltage"] > 10 else "?"
                    print(f"[{reading_count:04d}] {status_icon} "
                          f"V={data['voltage']:6.1f}V  "
                          f"I={data['current']:5.2f}A  "
                          f"T={data['temperature']:5.1f}°C  "
                          f"→ Published")
                else:
                    # Non-sensor lines (init messages etc) — just show them
                    if raw and not raw.startswith("["):
                        print(f"[ARDUINO] {raw}")

            except serial.SerialException as e:
                error_count += 1
                print(f"[SERIAL] Read error: {e}")
                if error_count > 10:
                    print("[SERIAL] Too many errors. Check USB connection.")
                    break
                time.sleep(0.5)

            except UnicodeDecodeError:
                pass  # skip garbled bytes at startup

    except KeyboardInterrupt:
        print(f"\n[BRIDGE] Stopped after {reading_count} readings.")

    finally:
        ser.close()
        mqtt_client.loop_stop()
        mqtt_client.disconnect()
        print("[BRIDGE] Connections closed.")


if __name__ == "__main__":
    main()
