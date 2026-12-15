"""Optional native Home Assistant MQTT discovery using Supervisor broker credentials."""

import json, os, threading, time, urllib.request
from network import stats

FIELDS = {
    "items": "Inventory items",
    "drives": "Hard drives",
    "photos": "Inventory photos",
    "online": "Online computers",
    "last_drive": "Last drive",
    "last_scan": "Last scan",
    "waiting": "Waiting for next drive",
    "scanning": "Drive scanning",
}
BASE = "gilbert_collective/household"


def discovery():
    for key, title in FIELDS.items():
        binary = key in ("waiting", "scanning")
        kind = "binary_sensor" if binary else "sensor"
        uid = "gilbert_collective_" + key
        config = dict(
            name=title,
            unique_id=uid,
            device=dict(
                identifiers=["gilbert_collective_home"],
                name="Gilbert Collective",
                manufacturer="Gilbert Collective",
            ),
            state_topic=BASE + "/state",
            availability_topic=BASE + "/availability",
            expire_after=90,
            value_template="{{ value_json['" + key + "'] }}",
        )
        if binary:
            config["value_template"] = (
                "{{ 'ON' if value_json['" + key + "'] else 'OFF' }}"
            )
        yield "homeassistant/" + kind + "/" + uid + "/config", config


def run(db):
    import paho.mqtt.client as mqtt

    while True:
        client = None
        try:
            req = urllib.request.Request(
                "http://supervisor/services/mqtt",
                headers={"Authorization": "Bearer " + os.environ["SUPERVISOR_TOKEN"]},
            )
            with urllib.request.urlopen(req, timeout=8) as r:
                broker = json.load(r)["data"]
            client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2, client_id="gilbert-collective-home"
            )
            client.username_pw_set(broker["username"], broker["password"])
            if broker.get("ssl"):
                client.tls_set()
            client.will_set(BASE + "/availability", "offline", 1, True)

            def ready(c, userdata, flags, reason, props):
                if reason.is_failure:
                    return
                for topic, config in discovery():
                    c.publish(topic, json.dumps(config), 1, True)
                c.publish(BASE + "/availability", "online", 1, True)

            client.on_connect = ready
            client.connect(broker["host"], int(broker["port"]), 30)
            client.loop_start()
            time.sleep(3)
            while client.is_connected():
                client.publish(BASE + "/state", json.dumps(stats(db)), 1, False)
                time.sleep(5)
        except Exception as e:
            print("Optional MQTT sensors unavailable:", type(e).__name__, flush=True)
        finally:
            if client:
                if client.is_connected():
                    client.publish(BASE + "/availability", "offline", 1, True)
                client.disconnect()
                client.loop_stop()
        time.sleep(60)
