from jarvis.actions import SPECS
from jarvis.engine import ActionError


class FakeDesktop:
    """Records actions instead of doing them."""

    def __init__(self, title="Notepad", failing=()):
        self.did, self.title, self.failing, self.waited = [], title, failing, 0
        for name in SPECS:
            setattr(self, name, self._recorder(name))

    def _recorder(self, name):
        def record(**args):
            if name in self.failing:
                raise ActionError(f"{name} failed")
            self.did.append((name, args))
            return f"{name} ok"

        return record

    def window_title(self):
        return self.title

    def window_id(self):
        return 1

    def wait_for_window(self, before, stopped, title=""):
        self.waited += 1

    def cancel(self):
        pass
