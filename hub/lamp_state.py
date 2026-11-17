"""Turns the Pi's MQTT lamp bridge messages into lamp state values, keeping the full current picture.

The bridge (src-tauri/src/mqtt.rs) publishes retained messages on change: desklamp/light/state (JSON), desklamp/lights/state
(Front, Back or Both) and desklamp/lamp/available (online or offline). The recorder subscribes and stores one lamp/state event per change.
Python 3.9 compatible, standard library only.
"""
import json

BASE = "desklamp"


class LampState:
    def __init__(self, base=BASE):
        self.base = base
        self.state = {"on": None, "brightness": None, "color_temp": None, "lights": None, "available": None}

    def topics(self):
        return [self.base + "/light/state", self.base + "/lights/state", self.base + "/lamp/available"]

    def update(self, topic, payload):
        """Apply one message. Returns a copy of the full state if it changed, otherwise None."""
        before = dict(self.state)
        text = (payload or "").strip()
        try:
            if topic == self.base + "/light/state":
                d = json.loads(text)
                self.state["on"] = d.get("state") == "ON"
                self.state["brightness"], self.state["color_temp"] = d.get("brightness"), d.get("color_temp")
            elif topic == self.base + "/lights/state":
                self.state["lights"] = text
            elif topic == self.base + "/lamp/available":
                self.state["available"] = text == "online"
            else:
                return None
        except (ValueError, AttributeError):
            return None
        return dict(self.state) if self.state != before else None
