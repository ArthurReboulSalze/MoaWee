"""Tests of the speech heard while the user speaks (pipeline/live.py), with made-up sounds and a fake model."""
import array
import json
import math
import random
import sys
import threading
import time
import unittest
import wave
import io
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import live  # noqa: E402
from connections import Error  # noqa: E402

RATE = 16000


def noise(seconds, loud=20, rate=RATE):
    chance = random.Random(3)
    return array.array("h", (chance.randint(-loud, loud) for _ in range(int(seconds * rate)))).tobytes()


def voice(seconds, loud=8000, rate=RATE):
    """Not speech, but it has its ups and downs: a syllable every quarter of a second."""
    return array.array("h", (int(loud * math.sin(i * 0.2) * (0.15 + abs(math.sin(i * math.pi * 4 / rate))))
                             for i in range(int(seconds * rate)))).tobytes()


def cut(sound, step=3200, **options):
    cutter = live.Cutter(options.pop("rate", RATE), **options)
    passages = [passage for at in range(0, len(sound), step) for passage in cutter.feed(sound[at:at + step])]
    last = cutter.flush()
    return passages + ([last] if last else [])


class Cutting(unittest.TestCase):
    def test_a_pause_closes_a_passage_and_nothing_spoken_is_lost(self):
        sound = noise(1) + voice(6) + noise(1) + voice(7) + noise(1) + voice(2) + noise(0.2)
        for step in (3200, 502, 100_000_000):  # whatever the pieces of the client
            passages = cut(sound, step)
            self.assertEqual(len(passages), 3)
            for passage, (start, end) in zip(passages, ((1, 7), (8, 15), (16, 18))):
                self.assertLessEqual(passage.start, start)
                self.assertGreater(passage.start, start - 1)
                self.assertGreaterEqual(passage.end, end - 0.05)
                self.assertEqual(passage.pcm, (sound + bytes(640))[round(passage.start * RATE) * 2:][:len(passage.pcm)])

    def test_a_short_passage_waits_for_a_longer_silence(self):
        self.assertEqual(len(cut(noise(1) + voice(1) + noise(1) + voice(1) + noise(1))), 1)
        self.assertEqual(len(cut(noise(1) + voice(1) + noise(2.5) + voice(1) + noise(1))), 2)

    def test_silence_a_click_or_a_steady_noise_give_nothing(self):
        click = array.array("h", [20000] * 500).tobytes()
        for sound in (bytes(320_000), noise(20), noise(20, 3000), noise(2) + click + noise(2)):
            self.assertEqual(cut(sound), [])
        cutter = live.Cutter(RATE)
        cutter.feed(noise(60))
        self.assertLess(len(cutter.sound), RATE * 2)  # an hour of silence takes no memory

    def test_a_far_voice_in_a_noisy_room_is_still_cut(self):
        self.assertEqual(len(cut(noise(1, 60) + voice(6, 800) + noise(1, 60) + voice(6, 800) + noise(1, 60))), 2)

    def test_a_speaker_who_never_pauses_is_cut_between_two_syllables(self):
        sound = voice(60)
        passages = cut(sound)
        self.assertGreater(len(passages), 2)
        self.assertEqual(b"".join(passage.pcm for passage in passages)[:len(sound)], sound)  # nothing lost, nothing twice
        for passage in passages[:-1]:
            self.assertLessEqual(passage.end - passage.start, live.LONGEST)
            self.assertLess(live.decibels(array.array("h", passage.pcm[-640:])), -15)

    def test_other_rates(self):
        for rate in (8000, 44100, 48000):
            sound = noise(1, rate=rate) + voice(6, rate=rate) + noise(1, rate=rate) + voice(6, rate=rate)
            self.assertEqual([round(p.end) for p in cut(sound, rate=rate)], [7, 14], rate)


class Texts(unittest.TestCase):
    def test_passages_follow_each_other(self):
        text = ""
        for part in ("Hello.", "Good day.", "こんにちは。", "元気ですか。", "Bye."):
            text += live.glue(text, part)
        self.assertEqual(text, "Hello. Good day. こんにちは。元気ですか。 Bye.")

    def test_no_capital_in_the_middle_of_a_sentence(self):
        for language, before, text, after in (
                # Heard on the Orange Pi, 23 December 2026.
                ("fr", "Le matin,", "Le jardin est calme", "le jardin est calme"),
                ("fr", "autour de la grande table", "Pour partager un repas simple", "pour partager un repas simple"),
                ("fr", "L'après-midi,", "Les enfants jouent", "les enfants jouent"),
                ("fr-FR", "Je viendrai", "L’après-midi.", "l’après-midi."),
                ("fr", "Je ne sais pas,", "Est-ce que tu viens ?", "est-ce que tu viens ?"),
                ("fr", "Demain,", "Peut-être.", "peut-être."), ("fr", "Il va", "À la mer", "à la mer"),
                ("fr", "Il a dit « oui »", "Et il est parti", "et il est parti"),
                ("en", "Until then,", "It's fine", "it's fine"), ("en", "We bought", "A small house", "a small house"),
                ("de", "Ich sehe", "Die Katze", "die Katze"), ("es", "Por la tarde,", "Los niños", "los niños"),
                ("it", "La mattina", "Nell'orto", "nell'orto"), ("pt", "De manhã,", "O jardim", "o jardim"),
                ("nl", "Ik zie", "Het huis", "het huis")):
            self.assertEqual(live.glue(before, text, language), " " + after)

    def test_a_capital_that_may_be_right_is_kept(self):
        for language, before, text in (
                ("fr", "Je viens.", "Le jardin"), ("fr", "Tu viens ?", "Oui"), ("fr", "Il a dit : « Non. »", "Et il est parti"),
                ("fr", "Voici :", "Le jardin"), ("fr", "Bon…", "Le jardin"), ("fr", "J'habite à", "La Rochelle"),
                ("fr", "Je lis", "L'Équipe"), ("fr", "Avec", "Marie"), ("fr", "Je vois", "Pierre et Paul"),
                ("fr", "La carte", "SD"), ("fr", "Le code", "LA"), ("fr", "De", "A à Z"), ("fr", "la note", "Enfants"),
                ("en", "Until then,", "I will wait"), ("en", "Tomorrow", "I'm away"), ("en", "Ask", "Will"),
                ("en", "We live in", "The Hague"), ("en", "The vitamin", "A"), ("en", "Come on", "Monday"),
                ("de", "Ich sehe", "Katzen"), ("de", "Kommen", "Sie mit"), ("de", "Ist das", "Ihr Hund"),
                ("de", "Ich fahre nach", "Den Haag"), ("nl", "Ik ken", "De Vries"),
                ("pl", "Rano,", "To jest"), ("auto", "Le matin,", "Le jardin"), ("ja", "はい", "OK")):
            self.assertEqual(live.glue(before, text, language), " " + text)
        self.assertEqual(live.glue("", "Le jardin", "fr"), "Le jardin")

    def test_dots_of_a_breath_are_left_out(self):
        self.assertEqual(live.tidy(" ... and then\n we left. "), "and then we left.")


class Speaking(unittest.TestCase):
    """A session, whose model answers « <n> », the number of its request, or what `answers` says."""

    def setUp(self):
        self.heard, self.answers, self.go = [], [], threading.Event()
        self.go.set()

    def hear(self, sound):
        with wave.open(io.BytesIO(sound)) as file:
            self.heard.append((file.getframerate(), file.getnframes() / file.getframerate()))
        number = len(self.heard)
        self.go.wait(5)
        answer = self.answers.pop(0) if self.answers else f"<{number}>"
        if isinstance(answer, Exception):
            raise answer
        return answer

    def session(self, **options):
        return live.Session(self.hear, **{"partials": False, **options})

    @staticmethod
    def events(session):
        seen, over = [], False
        while not over:
            fresh, over = session.follow(seen[-1][0] if seen else 0, 5)
            if not fresh and not over:
                raise AssertionError("no event came")
            seen += fresh
        return [event for _, event in seen]

    def test_each_passage_comes_while_the_user_speaks_then_the_whole(self):
        session = self.session()
        session.add(noise(1) + voice(6) + noise(1))
        (number, event), = session.follow(0, 5)[0]  # the session is still open
        self.assertEqual((event["type"], event["delta"], round(event["end"])), ("transcript.text.delta", "<1>", 7))
        session.add(voice(6))
        session.close()
        self.assertEqual(session.result(), {"text": "<1> <2>", "duration_s": 14.0})
        events = self.events(session)
        self.assertEqual("".join(e.get("delta", "") for e in events), "<1> <2>")
        self.assertEqual(events[-1], {"type": "transcript.text.done", "text": "<1> <2>", "duration_s": 14.0})
        self.assertEqual(session.follow(number, 0)[0][0][1]["delta"], " <2>")  # taken up where the client left

    def test_a_sentence_goes_on_in_the_preview_the_pieces_and_the_whole(self):
        for language in ("fr", ""):  # without a language, the model assumes French
            self.answers = ["Le matin,", "Le jardin est calme", "Le jardin est calme."]
            session = self.session(partials=True, language=language)
            session.partials = False
            session.add(noise(1) + voice(6) + noise(1))
            self.assertEqual(session.follow(0, 5)[0][0][1]["delta"], "Le matin,")
            with session.changed:
                session.partials = True
            session.add(voice(1.5))
            (_, event), = session.follow(1, 5)[0]
            self.assertEqual((event["type"], event["text"]), ("transcript.text.partial", "le jardin est calme"))
            session.partials = False
            session.add(voice(4.5) + noise(1))
            session.close()
            self.assertEqual(session.result()["text"], "Le matin, le jardin est calme.")
            self.assertEqual("".join(e.get("delta", "") for e in self.events(session)), "Le matin, le jardin est calme.")

    def test_a_preview_comes_first_and_becomes_the_text_when_nothing_more_was_said(self):
        session = self.session(partials=True)
        session.add(noise(1) + voice(1.5))
        (number, event), = session.follow(0, 5)[0]
        self.assertEqual(event, {"type": "transcript.text.partial", "text": "<1>"})
        session.add(voice(4) + noise(0.4))  # a breath
        (number, event), = session.follow(number, 5)[0]
        self.assertEqual(event["text"], "<2>")  # it takes the place of the first
        session.add(noise(0.6))
        (number, event), = session.follow(number, 5)[0]
        self.assertEqual((event["type"], event["delta"]), ("transcript.text.delta", "<2>"))
        self.assertEqual(len(self.heard), 2)  # already transcribed: no third request

    def test_a_final_text_never_waits_for_previews(self):
        session = self.session(partials=True)
        session.pace = 1.0  # a slow machine: looking at 6 seconds again would take 6
        session.add(noise(1) + voice(6))
        self.assertEqual(session.follow(0, 0.3)[0], [])
        session.add(noise(1) + voice(6) + noise(1) + voice(1))
        session.close()
        self.assertEqual([e["type"].rpartition(".")[2] for e in self.events(session)], ["delta", "delta", "delta", "done"])

    def test_a_slow_machine_cuts_sooner_and_the_next_session_knows(self):
        sound, paces = noise(1) + (voice(4) + noise(0.3)) * 3, {}
        for pace, passages in ((0.01, 1), (0.3, 3)):
            session = self.session(paces={"m": pace}, model="m")
            session.add(sound)
            session.close()
            session.result()
            self.assertEqual(sum(e["type"].endswith("delta") for e in self.events(session)), passages, pace)
        self.assertLess(session.paces["m"], 0.3)  # as seen: this model answers at once
        cutter = live.Cutter(RATE)
        cutter.hurry(50)  # however slow, a passage keeps a few words
        self.assertTrue(all(p.end - p.start >= live.SHORTEST for p in cutter.feed(sound)))

    def test_at_the_end_only_what_follows_the_last_breath_is_left_to_do(self):
        for pace, texts in ((0.3, ["<1>", " <2>"]), (0.01, ["<2>"])):  # quick enough: heard again as a whole
            self.heard.clear()
            session = self.session(partials=True, paces={"m": pace}, model="m")
            sound = noise(1) + voice(2.8) + noise(0.26)
            session.add(sound)
            (_, event), = session.follow(0, 5)[0]
            self.assertEqual(event["text"], "<1>")
            session.pace, session.partials = pace, False
            session.add(voice(2))
            session.close()
            session.result()
            deltas = [e for e in self.events(session) if e["type"].endswith("delta")]
            self.assertEqual([e["delta"] for e in deltas], texts)
            self.assertAlmostEqual(self.heard[-1][1], 2 if pace == 0.3 else 5.4, delta=0.3)
            self.assertAlmostEqual(sum(e["end"] - e["start"] for e in deltas), 5.4, delta=0.3)  # nothing lost or twice

    def test_a_piece_sent_again_counts_once_and_a_gap_is_refused(self):
        session, sound = self.session(), noise(1) + voice(6) + noise(0.3)
        self.assertEqual(session.add(sound[:5001], 0), 5001)  # cut in the middle of a sample
        self.assertEqual(session.add(sound[:9000], 0), 9000)
        self.assertEqual(session.add(sound[4000:6000], 4000), 9000)
        with self.assertRaises(Error) as refused:
            session.add(b"", 9001)
        self.assertEqual((refused.exception.http, refused.exception.code), (409, "audio_gap"))
        session.add(sound[9000:], 9000)
        session.close()
        self.assertEqual(session.result()["duration_s"], 7.3)
        self.assertAlmostEqual(self.heard[0][1], 6.7, delta=0.1)  # the voice, and what is kept around it
        with self.assertRaises(Error) as refused:
            session.add(sound)
        self.assertEqual(refused.exception.code, "session_closed")

    def test_silence_ends_with_an_empty_text_and_no_request(self):
        session = self.session()
        session.add(noise(3))
        session.close()
        self.assertEqual((session.result()["text"], self.heard), ("", []))

    def test_a_passage_is_tried_again_then_the_failure_is_said(self):
        late = Error(503, "service_unavailable", "stopped")
        self.answers = [late, "Better."]
        session = self.session()
        session.add(noise(1) + voice(6) + noise(1))
        self.assertEqual(session.follow(0, 5)[0][0][1]["delta"], "Better.")
        self.answers = [late] * 3
        session.add(voice(6) + noise(1))
        session.close()
        with self.assertRaises(Error) as failed:
            session.result()
        self.assertEqual((failed.exception.code, session.text), ("service_unavailable", "Better."))
        self.assertEqual(self.events(session)[-1]["error"]["code"], "service_unavailable")

    def test_without_audio_a_session_closes_itself_and_is_forgotten(self):
        gone = threading.Event()
        session = self.session(idle=0.3, gone=lambda one: gone.set())
        session.add(noise(1) + voice(2))
        self.assertEqual(session.result()["text"], "<1>")
        self.assertTrue(gone.wait(3))

    def test_a_dropped_session_leaves_nothing_running(self):
        session = self.session()
        session.add(noise(1) + voice(2))
        session.drop()
        self.assertEqual(session.follow(0, 1), ([], True))
        with self.assertRaises(Error):
            session.result()
        self.assertEqual(self.heard, [])

    def test_audio_too_far_ahead_is_refused(self):
        self.go.clear()
        session, ahead = self.session(), live.AHEAD
        self.addCleanup(setattr, live, "AHEAD", ahead)
        live.AHEAD = 10
        with self.assertRaises(Error) as refused:
            for _ in range(5):
                session.add(voice(6) + noise(1))
        self.assertEqual((refused.exception.http, refused.exception.code), (413, "audio_too_far_ahead"))
        session.drop()
        self.go.set()


class Opening(unittest.TestCase):
    def setUp(self):
        self.asked = []
        self.sessions = live.Sessions(lambda *asked: self.asked.append(asked) or (lambda sound: "x"))

    def test_what_a_session_may_be_told(self):
        opened = self.sessions.create({"model": "stt", "language": "fr", "clean": True, "rate": 48000})
        self.assertEqual((self.asked, opened["rate"], opened["expires_in_s"]), ([("stt", "fr", True)], 48000, 60))
        self.assertGreater(len(opened["id"]), 20)
        for wrong in ({"rate": 4000}, {"rate": "16000"}, {"rate": True}, {"partials": 1}, {"language": 3}, {"model": []}, {"clean": "1"}):
            with self.assertRaises(Error) as refused:
                self.sessions.create(wrong)
            self.assertEqual(refused.exception.code, "invalid_body")

    def test_a_few_at_once(self):
        opened = [self.sessions.create({})["id"] for _ in range(live.OPEN)]
        with self.assertRaises(Error) as refused:
            self.sessions.create({})
        self.assertEqual(refused.exception.http, 429)
        self.sessions.find(opened[0]).drop()
        self.sessions.create({})
        with self.assertRaises(Error) as refused:
            self.sessions.find(opened[0])
        self.assertEqual(refused.exception.http, 404)

    def test_an_event_on_the_wire(self):
        number, line = live.event(4, {"type": "x", "text": "é\n"}).decode().split("\n", 1)
        self.assertEqual((number, json.loads(line[len("data: "):])["text"], line[-2:]), ("id: 4", "é\n", "\n\n"))


if __name__ == "__main__":
    unittest.main()
