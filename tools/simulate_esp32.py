"""ESP32 Hardware Simulator for AirGuard IoT (v1.2: MQ-135 + MQ-2 + DHT11).

Run this script to test the full Dashboard + Backend + MQTT + Telegram pipeline
before connecting physical ESP32 hardware.

Usage:
    .\backend\.venv\Scripts\python.exe tools\simulate_esp32.py --device-id esp32-01 --token <DEVICE_TOKEN> --mqtt-pass <MQTT_PASS>
"""

import argparse
import json
import random
import time

import paho.mqtt.client as mqtt


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulate an AirGuard ESP32 device over MQTT.")
    parser.add_argument("--host", default="127.0.0.1", help="MQTT broker host")
    parser.add_argument("--port", type=int, default=1883, help="MQTT broker port")
    parser.add_argument("--device-id", default="esp32-01", help="DeviceId (also MQTT username)")
    parser.add_argument("--mqtt-pass", required=True, help="MQTT password for device")
    parser.add_argument("--token", required=True, help="Device token returned by POST /api/devices")
    parser.add_argument("--interval", type=float, default=5.0, help="Telemetry interval in seconds")
    args = parser.parse_args()

    state = {
        "mode": "auto",
        "fan": False,
        "warn": 300,
        "danger": 400,
        "mq2Warn": 300,
        "mq2Danger": 500,
        "cfgVersion": 1,
    }

    base = f"airguard/{args.device_id}"
    topic_telemetry = f"{base}/telemetry"
    topic_status = f"{base}/status"
    topic_cmd = f"{base}/cmd"
    topic_ack = f"{base}/ack"
    topic_config = f"{base}/config"
    topic_config_ack = f"{base}/config_ack"

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=args.device_id,
    )
    client.username_pw_set(args.device_id, args.mqtt_pass)
    client.will_set(topic_status, json.dumps({"online": False}), qos=1, retain=True)

    def on_connect(c, _u, _f, rc, _p=None):
        if rc == 0:
            print(f"[SIM] Connected to {args.host}:{args.port} as {args.device_id}")
            c.publish(
                topic_status,
                json.dumps({"online": True, "fw": "1.2.0-sim", "token": args.token}),
                qos=1,
                retain=True,
            )
            c.subscribe(topic_cmd, qos=1)
            c.subscribe(topic_config, qos=1)
        else:
            print(f"[SIM] Connect failed rc={rc}")

    def on_message(c, _u, msg):
        try:
            doc = json.loads(msg.payload.decode("utf-8"))
        except Exception:
            return

        if msg.topic == topic_cmd:
            cmd_id = doc.get("id", "")
            status = "ok"
            if "mode" in doc and doc["mode"] in ("auto", "manual"):
                state["mode"] = doc["mode"]
            if "fan" in doc and isinstance(doc["fan"], bool):
                if state["mode"] == "manual":
                    state["fan"] = doc["fan"]
                else:
                    status = "ignored"
            ack = {
                "id": cmd_id,
                "status": status,
                "mode": state["mode"],
                "fan": state["fan"],
                "token": args.token,
            }
            c.publish(topic_ack, json.dumps(ack), qos=1)
            print(f"[SIM] CMD {doc} -> ACK {status} (mode={state['mode']}, fan={state['fan']})")

        elif msg.topic == topic_config:
            v = int(doc.get("v", 0))
            warn = int(doc.get("warn", state["warn"]))
            danger = int(doc.get("danger", state["danger"]))
            mq2_warn = int(doc.get("mq2Warn", state["mq2Warn"]))
            mq2_danger = int(doc.get("mq2Danger", state["mq2Danger"]))
            if not (0 < warn < danger) or not (0 < mq2_warn < mq2_danger):
                st = "invalid"
            elif v <= state["cfgVersion"]:
                st = "stale"
            else:
                state.update(
                    warn=warn,
                    danger=danger,
                    mq2Warn=mq2_warn,
                    mq2Danger=mq2_danger,
                    cfgVersion=v,
                )
                st = "ok"
            ack = {
                "v": v,
                "status": st,
                "warn": state["warn"],
                "danger": state["danger"],
                "mq2Warn": state["mq2Warn"],
                "mq2Danger": state["mq2Danger"],
                "token": args.token,
            }
            c.publish(topic_config_ack, json.dumps(ack), qos=1)
            print(f"[SIM] CONFIG v={v} -> {st}")

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.host, args.port, keepalive=20)
    client.loop_start()

    try:
        while True:
            gas = random.randint(140, 240)
            mq2 = random.randint(110, 210)
            temp = round(random.uniform(25.5, 29.5), 1)
            hum = round(random.uniform(55.0, 70.0), 0)
            level = "normal"
            if gas >= state["danger"] or mq2 >= state["mq2Danger"]:
                level = "danger"
            elif gas >= state["warn"] or mq2 >= state["mq2Warn"]:
                level = "warning"
            fan_out = True if level == "danger" else (
                state["fan"] if state["mode"] == "manual" else (level == "warning")
            )
            payload = {
                "ts": int(time.time()),
                "gas": gas,
                "mq2": mq2,
                "temp": temp,
                "hum": hum,
                "mode": state["mode"],
                "fan": fan_out,
                "level": level,
                "token": args.token,
            }
            client.publish(topic_telemetry, json.dumps(payload), qos=1)
            print(f"[SIM] Telemetry: mq135={gas} mq2={mq2} T={temp}C H={hum}% mode={state['mode']} fan={fan_out}")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n[SIM] Stopping simulator...")
    finally:
        client.publish(topic_status, json.dumps({"online": False}), qos=1, retain=True)
        client.loop_stop()
        client.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
