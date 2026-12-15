"""Opt-in daily GPT quota. All state transitions run under the monitor lock."""
from .i18n import Message
from .model import GPT_GROUP
from .pipe import Unavailable


class Guard:
    def __init__(self, db, notify):
        self.db = db
        self.notify = notify
        self.reset()

    def reset(self):
        self.state = "checking" if self.db.enabled or self.db.protection.previous else "off"
        self.message = ""
        self.next_check = 0

    def status(self, day):
        p = self.db.protection.for_day(day)
        return dict(enabled=self.db.enabled, state=self.state, message=self.message,
                    extra=p.extra, paused=bool(p.paused), ownsSelection=bool(p.previous))

    def adjust(self, day, obj):
        if not self.db.enabled or obj.get("day") != day:
            raise ValueError()
        action = obj["action"]
        if action == "extra":
            amount = obj["amount"]
            p = self.db.protection.for_day(day)
            if type(amount) is not int or not 1 <= amount <= 1_000_000 - p.extra:
                raise ValueError()
            self.db.guard_update(day, extra=p.extra + amount)
        elif action in ("pause", "resume"):
            self.db.guard_update(day, paused=action == "pause")
        else:
            raise ValueError()
        self.reset()

    def restore(self, reader, day):
        previous = self.db.protection.previous
        if not previous:
            return
        current, choices = reader.selector(require_rule=False)
        # A manual change or a reloaded profile has already released the block.
        if current == "REJECT":
            if previous not in choices:
                raise Unavailable(Message("error.renamed"))
            reader.select_gpt(previous)
            if reader.selector(require_rule=False)[0] == "REJECT":
                raise Unavailable(Message("error.restore"))
        self.db.guard_update(day, previous="")

    def _block(self, day, reader, connections, now):
        targets = [c for c in connections if isinstance(c.get("chains"), list) and GPT_GROUP in c["chains"]]
        if self.state == "blocked" and not targets and now < self.next_check:
            return
        current, _ = reader.selector()
        if current != "REJECT":
            # Commit the charged bytes and the return node before the first write.
            self.db.flush()
            self.db.guard_update(day, previous=current)
            try:
                reader.select_gpt("REJECT")
            except Unavailable:
                # A definite refusal is different from a lost reply. On a timeout
                # keep the recovery record in case the switch actually succeeded.
                self.db.guard_update(day, previous="")
                raise
            if reader.selector()[0] != "REJECT":
                self.db.guard_update(day, previous="")
                raise Unavailable(Message("error.verify"))
        owned = bool(self.db.protection.previous)
        # Only use IDs from this sample. There is deliberately no bulk disconnect.
        failed = False
        for connection in targets[:64]:
            try:
                reader.close_gpt(connection)
            except OSError:
                failed = True
                break
            except Unavailable:
                failed = True
        if failed:
            raise Unavailable(Message("error.close"))
        if self.state not in ("blocked", "manual"):
            self.notify(Message("notify.block")
                        if owned else Message("notify.manual"))
        self.state = "blocked" if owned else "manual"
        self.message = ""
        self.next_check = now + 2

    def tick(self, day, reader, connections, now):
        db = self.db
        if not db.enabled and not db.protection.previous:
            return
        if self.state == "error" and now < self.next_check:
            return
        try:
            p = db.protection.for_day(day)
            active = db.enabled and not p.paused
            if active:
                limit = (db.limit + p.extra) * 1_000_000
                cost = db.gpt_cost(day)
                if cost >= limit:
                    self._block(day, reader, connections, now)
                    return
                if not p.warned and cost * 5 >= limit * 4:
                    db.flush()
                    db.guard_update(day, warned=True)
                    self.notify(Message("notify.early", remaining=f"{(limit-cost)/1e6:,.1f}"))
            if p.previous:
                self.restore(reader, day)
                self.notify(Message("notify.restored"))
            if active:
                if self.state not in ("armed", "manual") or now >= self.next_check:
                    current, _ = reader.selector()
                    self.state = "manual" if current == "REJECT" else "armed"
                    self.next_check = now + 20
            else:
                self.state = "paused" if db.enabled else "off"
            self.message = ""
        except Exception as exc:
            # Keep counting on control errors. Retry against a fresh snapshot.
            message = exc.args[0] if isinstance(exc, Unavailable) else Message("error.control")
            if message != self.message:
                self.notify(Message("notify.error", reason=message))
            self.state, self.message = "error", message
            self.next_check = now + 3
