"""
fake_publisher.py
─────────────────
Simulates the ESP32 publishing sensor data over MQTT.
Works with both local Mosquitto and HiveMQ Cloud.

Usage (local Mosquitto — no setup needed):
    python fake_publisher.py --scenario mixed

Usage (HiveMQ Cloud — set env vars first):
    Windows PowerShell:
        $env:MQTT_HOST="abc123.s1.eu.hivemq.cloud"
        $env:MQTT_PORT="8883"
        $env:MQTT_USER="your_username"
        $env:MQTT_PASS="your_password"
        $env:MQTT_TLS="true"
        python fake_publisher.py --scenario mixed

    Mac/Linux:
        MQTT_HOST="abc123.s1.eu.hivemq.cloud" MQTT_PORT=8883 \
        MQTT_USER="your_username" MQTT_PASS="your_password" \
        MQTT_TLS="true" python fake_publisher.py --scenario mixed
"""

import json
import os
import time
import random
import argparse
import paho.mqtt.client as mqtt

# ─── Broker config from environment (same pattern as backend) ─────────────────
BROKER_HOST = os.getenv("MQTT_HOST", "localhost")
BROKER_PORT  = int(os.getenv("MQTT_PORT", "1883"))
BROKER_USER  = os.getenv("MQTT_USER", "")
BROKER_PASS  = os.getenv("MQTT_PASS", "")
USE_TLS      = os.getenv("MQTT_TLS", "false").lower() == "true"
TOPIC        = "breaker/sensors"
INTERVAL     = 1.0


# ─── Scenario generators ──────────────────────────────────────────────────────
def normal_reading():
    return {
        "voltage":     round(random.normalvariate(220, 4), 2),
        "current":     round(random.normalvariate(8, 1), 2),
        "temperature": round(random.normalvariate(35, 3), 2),
        "vibration":   0,
    }

def warning_reading():
    return {
        "voltage":     round(random.normalvariate(210, 12), 2),
        "current":     round(random.normalvariate(14, 2), 2),
        "temperature": round(random.normalvariate(65, 6), 2),
        "vibration":   random.choice([0, 1]),
    }

def fault_reading():
    fault_type = random.choice(["overcurrent", "overvoltage", "overtemp"])
    if fault_type == "overcurrent":
        return {"voltage": round(random.normalvariate(215, 5), 2),
                "current": round(random.normalvariate(23, 2), 2),
                "temperature": round(random.normalvariate(76, 4), 2),
                "vibration": 1}
    elif fault_type == "overvoltage":
        return {"voltage": round(random.normalvariate(268, 5), 2),
                "current": round(random.normalvariate(18, 1), 2),
                "temperature": round(random.normalvariate(68, 3), 2),
                "vibration": 1}
    else:
        return {"voltage": round(random.normalvariate(205, 5), 2),
                "current": round(random.normalvariate(16, 1), 2),
                "temperature": round(random.normalvariate(92, 4), 2),
                "vibration": 1}

GENERATORS   = {"normal": normal_reading, "warning": warning_reading, "fault": fault_reading}
MIXED_CYCLE  = (["normal"] * 10) + (["warning"] * 4) + (["fault"] * 2)


# ─── Main ─────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Fake ESP32 MQTT Publisher")
    parser.add_argument("--scenario", default="mixed",
                        choices=["normal", "warning", "fault", "mixed"])
    args = parser.parse_args()

    client = mqtt.Client(client_id="fake_esp32")

    if BROKER_USER and BROKER_PASS:
        client.username_pw_set(BROKER_USER, BROKER_PASS)

    if USE_TLS:
        client.tls_set()

    def on_connect(c, userdata, flags, rc):
        if rc == 0:
            broker_label = "HiveMQ Cloud" if USE_TLS else "Local Mosquitto"
            print(f"[MQTT] Connected to {broker_label} ({BROKER_HOST}:{BROKER_PORT})")
            print(f"[MQTT] Publishing to '{TOPIC}' every {INTERVAL}s")
            print(f"[MQTT] Scenario: {args.scenario}\n")
        else:
            print(f"[MQTT] Connection failed (rc={rc})")
            if rc == 4:
                print("[MQTT] Bad username or password — check your MQTT_USER and MQTT_PASS")

    client.on_connect = on_connect

    try:
        client.connect(BROKER_HOST, BROKER_PORT)
        client.loop_start()
    except ConnectionRefusedError:
        print("ERROR: Could not connect to MQTT broker.")
        if USE_TLS:
            print("Check your HiveMQ credentials and that MQTT_HOST is correct.")
        else:
            print("Make sure Mosquitto is running:  mosquitto -v")
        return

    cycle_idx     = 0
    reading_count = 0

    try:
        while True:
            if args.scenario == "mixed":
                scenario_name = MIXED_CYCLE[cycle_idx % len(MIXED_CYCLE)]
                cycle_idx += 1
            else:
                scenario_name = args.scenario

            reading = GENERATORS[scenario_name]()
            client.publish(TOPIC, json.dumps(reading))
            reading_count += 1

            icon = {"normal": "✓", "warning": "⚠", "fault": "✗"}[scenario_name]
            print(f"[{reading_count:04d}] {icon} {scenario_name.upper():8s} | "
                  f"V={reading['voltage']:6.1f}V  "
                  f"I={reading['current']:5.1f}A  "
                  f"T={reading['temperature']:5.1f}°C  "
                  f"Vib={int(reading['vibration'])}")

            time.sleep(INTERVAL)

    except KeyboardInterrupt:
        print(f"\n[MQTT] Stopped after {reading_count} readings.")
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
