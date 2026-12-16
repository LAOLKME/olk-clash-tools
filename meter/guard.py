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
        self.follow_node = ""
        self.next_check = 0

    def status(self, day):
        p = self.db.protection.for_day(day)
        return dict(enabled=self.db.enabled, mode=self.db.mode, state=self.state, message=self.message,
                    followNode=self.follow_node if self.state == "following" else "",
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
        saved = self.db.protection
        if not saved.previous:
            return
        current, choices = reader.selector(require_rule=False)
        # Restore only a selection still owned by this tool.
        if current == saved.target:
            if saved.previous not in choices:
                raise Unavailable(Message("error.renamed"))
            reader.select_gpt(saved.previous)
            if reader.selector(require_rule=False)[0] != saved.previous:
                raise Unavailable(Message("error.restore"))
        self.db.guard_update(day, previous="", target="")

    def _select(self, reader, day, current, target):
        # Save the original node once, even if the primary changes several times.
        # Keep this record on a lost reply in case the change took effect.
        old = self.db.protection
        self.db.flush()
        previous = current if target == "REJECT" else (old.previous or current)
        self.db.guard_update(day, previous=previous, target=target)
        try:
            reader.select_gpt(target)
        except Unavailable:
            self.db.guard_update(day, previous=old.previous, target=old.target)
            raise
        actual = reader.selector(require_reject=target == "REJECT")[0]
        if actual != target:
            self.db.guard_update(day, previous=old.previous, target=old.target)
            raise Unavailable(Message("error.verify" if target == "REJECT" else "error.followVerify"))

    def _follow(self, day, reader, now):
        if self.state == "following" and now < self.next_check:
            return
        current, choices = reader.selector(require_reject=False)
        saved = self.db.protection
        if saved.previous and current != saved.target and saved.target in choices:
            # The user made a different GPT selection. Do not undo it at midnight.
            self.db.guard_update(day, previous="", target="", paused=True)
            self.state, self.message = "paused", ""
            self.notify(Message("notify.override"))
            return
        if current == "REJECT":
            self.state, self.message = "manual", ""
            return
        target, active = reader.follow_choice(choices)
        if current != target:
            self._select(reader, day, current, target)
        if self.state != "following":
            self.notify(Message("notify.follow"))
        self.follow_node = active
        self.state, self.message = "following", ""
        self.next_check = now + 5

    def _block(self, day, reader, connections, now):
        targets = [c for c in connections if isinstance(c.get("chains"), list) and GPT_GROUP in c["chains"]]
        if self.state == "blocked" and not targets and now < self.next_check:
            return
        current, _ = reader.selector()
        if current != "REJECT":
            self._select(reader, day, current, "REJECT")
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
            follow = db.mode == "follow"
            if active:
                limit = (db.limit + p.extra) * 1_000_000
                cost = db.gpt_cost(day)
                if cost >= limit:
                    if p.previous and (p.target == "REJECT") != (db.mode == "block"):
                        self.restore(reader, day)
                    if follow:
                        self._follow(day, reader, now)
                    else:
                        self._block(day, reader, connections, now)
                    return
                if not p.warned and cost * 5 >= limit * 4:
                    db.flush()
                    db.guard_update(day, warned=True)
                    self.notify(Message("notify.earlyFollow" if follow else "notify.early",
                                        remaining=f"{(limit-cost)/1e6:,.1f}"))
            if p.previous:
                self.restore(reader, day)
                self.notify(Message("notify.restored"))
            if active:
                if self.state not in ("armed", "manual") or now >= self.next_check:
                    if follow:
                        current, choices = reader.selector(require_reject=False)
                        if current != "REJECT":
                            reader.follow_choice(choices)
                    else:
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
