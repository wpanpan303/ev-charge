"""MQTT transport shared by the cloud and the local acceptance peer."""
import json
import logging

from paho.mqtt import client as mqtt

from src.cloud.messages import topics, unpack


class Bus:
    def __init__(self, config, subscriptions, receive):
        self.settings = config["mqtt"]
        self.topics = topics(config)
        self.subscriptions = subscriptions
        self.receive = receive
        self.ready = False
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.on_connect = self._connect
        self.client.on_subscribe = self._subscribe
        self.client.on_disconnect = self._disconnect
        self.client.on_message = self._message
        self.client.reconnect_delay_set(1, 5)

    def _connect(self, client, userdata, flags, reason, properties):
        if not reason.is_failure:
            client.subscribe([(self.topics[name], qos) for name, qos in self.subscriptions.items()])

    def _subscribe(self, client, userdata, mid, codes, properties):
        self.ready = bool(codes) and all(not code.is_failure for code in codes)

    def _disconnect(self, client, userdata, flags, reason, properties):
        self.ready = False

    def _message(self, client, userdata, message):
        try:
            payload = unpack(message.payload)
        except (ValueError, UnicodeError, RecursionError):
            logging.getLogger(__name__).warning("Invalid JSON on %s", message.topic)
            return
        for name in self.subscriptions:
            if self.topics[name] == message.topic:
                self.receive(name, payload)
                return

    def start(self):
        cfg = self.settings
        self.client.connect_async(cfg["host"], cfg["port"], cfg["keepalive_seconds"])
        self.client.loop_start()

    def close(self):
        self.client.disconnect()
        self.client.loop_stop()

    def publish(self, name, payload, qos=1):
        if not self.ready:
            return False
        return self.client.publish(self.topics[name], json.dumps(payload, allow_nan=False),
                                   qos=qos, retain=False).rc == mqtt.MQTT_ERR_SUCCESS
