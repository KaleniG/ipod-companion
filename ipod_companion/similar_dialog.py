"""Deciding about songs that are alike."""
import datetime

from gi.repository import Adw, GLib, Gtk, Pango

from .player import DialogPlayer, ListenButton, clock
from .song_list import KINDS


class SimilarDialog(Adw.Dialog):
    """Asks about pairs of songs, one after the other.

    done(merges, apart, later) gets lists of pairs. A merge is (the one that goes, the one that stays).
    """

    def __init__(self, window, pairs, done):
        super().__init__(title="Similar Songs", content_width=620, follows_content_size=False)
        self.pairs = list(pairs)
        self.count = len(self.pairs)
        self.window = window
        self.listeners = []
        self.merges, self.apart, self.later = [], [], []
        view = Adw.ToolbarView()
        self.set_child(view)
        header = Adw.HeaderBar()
        self.heading = Adw.WindowTitle(title="Similar Songs")
        header.set_title_widget(self.heading)
        view.add_top_bar(header)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=6, margin_bottom=24, margin_start=18,
                           margin_end=18)
        view.set_content(Gtk.ScrolledWindow(child=self.box, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                            propagate_natural_height=True))
        self.box.append(Gtk.Label(label="Is this the same song twice?", css_classes=["title-2"], wrap=True,
                                  justify=Gtk.Justification.CENTER))
        self.cards = Adw.WrapBox(child_spacing=12, line_spacing=12, align=0.5, justify=Adw.JustifyMode.FILL,
                                 justify_last_line=True)
        self.box.append(self.cards)
        buttons = Adw.WrapBox(child_spacing=8, line_spacing=8, align=0.5, halign=Gtk.Align.CENTER)
        for label, action in (("Keep Both", lambda: self._decide(self.apart)), ("Decide Later", lambda: self._decide(self.later))):
            button = Gtk.Button(label=label, css_classes=["pill"])
            button.connect("clicked", lambda *_, run=action: run())
            buttons.append(button)
        self.box.append(buttons)
        self.box.append(Gtk.Label(label="Your answers are kept on the iPod, so you are only asked once. Close this to decide "
                                        "about the rest later.", css_classes=["dim-label", "caption"], wrap=True,
                                  justify=Gtk.Justification.CENTER))
        self.controls = DialogPlayer(window, simple=True)
        view.add_bottom_bar(self.controls)

        def closed(*_):
            self.controls.release()
            self._forget_listeners()
            window.end_preview()
            done(self.merges, self.apart, self.later + self.pairs)
        self.connect("closed", closed)
        self._show()

    def _forget_listeners(self):
        for button in self.listeners:
            button.release()
        self.listeners = []

    def _show(self):
        self.window.preview.stop()
        self._forget_listeners()
        if not self.pairs:
            self.close()
            return
        if self.count > 1:
            self.heading.set_subtitle(f"{self.count - len(self.pairs) + 1} of {self.count}")
        while child := self.cards.get_first_child():
            self.cards.remove(child)
        one, other = self.pairs[0]
        self.cards.append(self._card(one, other))
        self.cards.append(self._card(other, one))

    def _card(self, song, other):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, css_classes=["card", "similar-card"], hexpand=True,
                       width_request=250)
        for text, classes in ((song.title, ["heading"]), (song.artist or "Unknown artist", []), (song.album, ["dim-label"])):
            card.append(Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=classes))
        when = datetime.datetime.fromtimestamp(song.added)
        facts = (clock(song.seconds), f"{song.format}, {GLib.format_size(song.size)}", KINDS[song.kind],
                 f"Added {when.strftime('%x')}")
        card.append(Gtk.Label(label="\n".join(facts), xalign=0, css_classes=["caption", "dim-label", "numeric"], margin_top=6,
                              vexpand=True, yalign=0))
        row = Gtk.Box(spacing=6, margin_top=8)
        keep = Gtk.Button(label="Keep Only This One", hexpand=True)
        keep.connect("clicked", lambda *_: self._merge(other, song))
        row.append(keep)
        if self.window.player.available:
            listen = ListenButton(self.window, song)
            self.listeners.append(listen)
            row.append(listen)
        card.append(row)
        return card

    def _decide(self, answers):
        answers.append(self.pairs.pop(0))
        self._show()

    def _merge(self, gone, stays):
        self.merges.append((gone, stays))
        # nothing left to ask about the one that goes
        self.pairs = [p for p in self.pairs[1:] if gone not in p]
        self._show()
