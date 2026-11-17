"""Best-effort MQTT publishing for the Mac tools (activity logger, labelling tool).

Files are always the source of truth; if the broker is unreachable this just drops the message and the file keeps it.
Login comes from MQTT_USER and MQTT_PASSWORD (environment or an env file), never the command line.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import envelope  # noqa: E402


def load_env_file(path):
    with open(os.path.expanduser(path)) as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            os.environ.setdefault(k.strip(), v)


class Publisher:
    def __init__(self, host, port=1883, client_id="deskhub-tool", log=print):
        import paho.mqtt.client as mqtt
        self.log = log
        self.sent = 0
        self.connected = False
        c = mqtt.Client(client_id=client_id)
        user = os.environ.get("MQTT_USER")
        if user:
            c.username_pw_set(user, os.environ.get("MQTT_PASSWORD", ""))
        c.max_queued_messages_set(5000)

        def on_connect(cl, ud, fl, rc, *x):
            self.connected = (rc == 0)
            log("mqtt %s (rc=%s)" % ("connected" if rc == 0 else "refused", rc))

        def on_disconnect(cl, ud, rc, *x):
            self.connected = False
            log("mqtt disconnected (rc=%s), files keep recording" % rc)
        c.on_connect, c.on_disconnect = on_connect, on_disconnect
        c.connect_async(host, port, keepalive=30)
        c.loop_start()
        self.c = c

    def publish(self, env):
        try:
            self.c.publish("desk/%s/%s" % (env["source"], env["signal"]), envelope.dumps(env), qos=1)
            self.sent += 1
        except Exception:  # noqa: BLE001
            pass

    def close(self):
        try:
            self.c.loop_stop()
            self.c.disconnect()
        except Exception:  # noqa: BLE001
            pass
