import unittest

from pyvmm.events import EventBus, StopEvent


class EventBusTests(unittest.TestCase):
    def test_subscribe_publish_unsubscribe(self) -> None:
        bus = EventBus()
        received: list[StopEvent] = []
        bus.subscribe(StopEvent, received.append)
        event = StopEvent("breakpoint", 0x1000)
        bus.publish(event)
        bus.unsubscribe(StopEvent, received.append)
        bus.publish(StopEvent("ignored", 0))
        self.assertEqual(received, [event])
