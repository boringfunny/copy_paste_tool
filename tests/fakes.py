import queue


class FakeClipboard:
    def __init__(self):
        self.copied = []

    def write_text(self, text, owner):
        self.copied.append(("text", text))

    def write_image(self, image, owner):
        self.copied.append(("image", image.copy()))


class FakeMonitor:
    def __init__(self, on_snapshot, on_error):
        self.on_snapshot, self.on_error = on_snapshot, on_error
        self.generation = 0
        self.hwnd = 1
        self.clipboard = FakeClipboard()
        self.enabled = False

    def start(self, enabled=True):
        self.set_enabled(enabled)

    def set_enabled(self, enabled):
        self.generation += 1
        self.enabled = enabled

    def stop(self):
        self.enabled = False


class NullHistoryService:
    def __init__(self):
        self.events = queue.Queue()

    def start(self, enabled=True):
        pass

    def set_enabled(self, enabled):
        pass

    def request(self, operation, **args):
        if operation == "page":
            self.events.put({"type": "page", **args, "rows": [], "total": 0})

    def close(self):
        pass
