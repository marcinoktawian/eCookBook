"""Tests for serve.py:  python -m unittest discover server"""

import hashlib
import http.client
import json
import socket
import tempfile
import threading
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import serve

REPO_RECIPES = Path(__file__).resolve().parent.parent / "recipes"

SAMPLE = {
    "title": "Placki: ziemniaczane",
    "tags": ["polskie", "wegetariańskie"],
    "ingredients": ["1 kg ziemniaków", "1 jajko"],
    "steps": ["Zetrzyj ziemniaki.", "Smaż na złoto."],
}


class FormatTest(unittest.TestCase):
    def test_slugify_transliterates_polish(self):
        self.assertEqual(serve.slugify("Żurek z białą kiełbasą!"), "zurek-z-biala-kielbasa")
        self.assertEqual(serve.slugify("???"), "przepis")

    def test_render_then_parse_round_trips(self):
        self.assertEqual(serve.parse(serve.render(SAMPLE)), SAMPLE)

    def test_parses_hand_written_repo_recipe(self):
        r = serve.parse((REPO_RECIPES / "zurek.md").read_text(encoding="utf-8"))
        self.assertEqual(r["title"], "Żurek z białą kiełbasą")
        self.assertEqual(r["tags"], ["zupy", "mięso", "polskie"])
        self.assertEqual(len(r["ingredients"]), 14)
        self.assertEqual(len(r["steps"]), 7)
        self.assertTrue(r["steps"][0].startswith("Boczek pokrój"))  # "1. " stripped

    def test_validate_keeps_the_file_format_intact(self):
        r = serve.validate({"title": "a\nb", "tags": ["x, y", "[z]", "x, y"], "ingredients": ["", " s "]})
        self.assertEqual(r["title"], "a b")
        self.assertEqual(r["tags"], ["x y", "z"])
        self.assertEqual(r["ingredients"], ["s"])

    def test_validate_rejects_bad_input(self):
        for bad in [None, {"title": ""}, {"title": 5}, {"title": "x", "tags": "zupy"}, {"title": "x" * 201}]:
            with self.assertRaises(serve.BadRequest):
                serve.validate(bad)


RECIPES = [
    {"name": "krem-z-cukinii", "title": "Krem z cukinii", "tags": ["zupy"], "ingredients": ["2 cukinie", "cebula"]},
    {"name": "pasta-al-limone", "title": "Pasta al limone", "tags": [], "ingredients": ["2 żółte cukinie", "cytryna"]},
    {"name": "zupa-pomidorowa", "title": "Zupa pomidorowa", "tags": ["zupy"], "ingredients": ["500 g passaty"]},
    {"name": "krem-z-pomidorow", "title": "Krem z pomidorów", "tags": ["zupy"], "ingredients": ["pomidory"]},
    {"name": "kurczak-tso", "title": "Kurczak generała Tso", "tags": [], "ingredients": ["400 g kurczaka"]},
    {"name": "burrito", "title": "Burrito z kurczakiem", "tags": [], "ingredients": ["piersi z kurczaka"]},
]


class SearchTest(unittest.TestCase):
    def test_matches_word_starts_so_endings_and_recognition_slips_still_hit(self):
        # "cukimią" is what whisper base actually heard for "cukinią" in testing.
        self.assertEqual(serve.search(RECIPES, "coś z cukimią"), ["krem-z-cukinii", "pasta-al-limone"])

    def test_needs_every_word_when_possible_and_ranks_title_hits_first(self):
        # Krem z pomidorów is a tomato soup too (tag "zupy"), but only one word is in its title.
        self.assertEqual(serve.search(RECIPES, "Zupa pomidorowa."), ["zupa-pomidorowa", "krem-z-pomidorow"])
        self.assertEqual(serve.search(RECIPES, "Kurczak"), ["burrito", "kurczak-tso"])

    def test_falls_back_to_any_word(self):
        found = serve.search(RECIPES, "zupa z kurczaka")  # no recipe has both
        self.assertIn("zupa-pomidorowa", found)
        self.assertIn("burrito", found)

    def test_short_words_match_their_other_forms(self):
        self.assertIn("krem-z-cukinii", serve.search(RECIPES, "zupy"))  # tag "zupy" via "zup"

    def test_one_letter_tolerance_does_not_reach_unrelated_words(self):
        recipes = RECIPES + [{"name": "omlet", "title": "Omlet", "tags": [], "ingredients": ["cukier puder"]}]
        self.assertNotIn("omlet", serve.search(recipes, "coś z cukimią"))

    def test_misheard_fragments_do_not_flood_the_results(self):
        # What whisper base actually heard for "zupa pomidorowa" from the reader's microphone.
        found = serve.search(RECIPES, "Zupa to mi dorowa.")
        self.assertEqual(found[0], "zupa-pomidorowa")  # title hit ranks first
        self.assertNotIn("kurczak-tso", found)  # "to" no longer matches "Tso"

    def test_silence_or_stop_words_only_find_nothing(self):
        self.assertEqual(serve.search(RECIPES, ""), [])
        self.assertEqual(serve.search(RECIPES, "coś z"), [])


class FakeStt(BaseHTTPRequestHandler):
    heard = "coś z cukinią"
    received = b""

    def do_POST(self):
        FakeStt.received = self.rfile.read(int(self.headers["Content-Length"]))
        body = json.dumps({"text": FakeStt.heard}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class VoiceSearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        store = serve.Store(self.tmp.name)
        for r in RECIPES:
            store.create(serve.validate({**r, "steps": ["x"]}))
        self.stt = ThreadingHTTPServer(("127.0.0.1", 0), FakeStt)
        threading.Thread(target=self.stt.serve_forever, daemon=True).start()
        stt_url = f"http://127.0.0.1:{self.stt.server_address[1]}/transcribe"
        self.server = serve.make_server(self.tmp.name, "127.0.0.1", 0, stt_url)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        for s in (self.server, self.stt):
            s.shutdown()
            s.server_close()
        self.tmp.cleanup()

    def post_audio(self, audio):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1])
        conn.request("POST", "/api/voice-search", body=audio, headers={"Content-Type": "application/octet-stream"})
        resp = conn.getresponse()
        return resp.status, resp.read().decode()

    def test_forwards_audio_and_answers_in_lines_the_reader_parses(self):
        status, body = self.post_audio(b"\x01\x02" * 1000)
        self.assertEqual(status, 200)
        self.assertEqual(FakeStt.received, b"\x01\x02" * 1000)
        self.assertEqual(body, "q: coś z cukinią\nkrem-z-cukinii.md\npasta-al-limone.md\n")

    def test_rejects_recordings_longer_than_the_reader_makes(self):
        self.assertEqual(self.post_audio(b"\0" * (serve.MAX_AUDIO_BYTES + 2))[0], 400)

    def test_speech_service_down_is_a_clear_error(self):
        self.server.RequestHandlerClass.stt_url = "http://127.0.0.1:9/transcribe"  # nothing listens there
        self.assertEqual(self.post_audio(b"\0\0")[0], 502)


class ServerCase(unittest.TestCase):
    """A real server on a free port over a temporary recipe folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = serve.make_server(self.tmp.name, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, method, path, body=None, content_type="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1])
        headers = {"Content-Type": content_type} if body is not None else {}
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, json.loads(data) if data and resp.getheader("Content-Type", "").startswith("application/json") else data


class ApiTest(ServerCase):
    def test_create_read_update_delete(self):
        status, created = self.request("POST", "/api/recipes", SAMPLE)
        self.assertEqual(status, 201)
        self.assertEqual(created["name"], "placki-ziemniaczane")

        status, again = self.request("POST", "/api/recipes", SAMPLE)
        self.assertEqual(again["name"], "placki-ziemniaczane-2")  # no overwrite on same title

        status, listed = self.request("GET", "/api/recipes")
        self.assertEqual({r["name"] for r in listed}, {"placki-ziemniaczane", "placki-ziemniaczane-2"})

        status, updated = self.request("PUT", "/api/recipes/placki-ziemniaczane", {**SAMPLE, "title": "Placki"})
        self.assertEqual((status, updated["title"]), (200, "Placki"))

        status, _ = self.request("DELETE", "/api/recipes/placki-ziemniaczane")
        self.assertEqual(status, 204)
        self.assertEqual(self.request("GET", "/api/recipes/placki-ziemniaczane")[0], 404)
        trashed = list((Path(self.tmp.name) / ".trash").glob("placki-ziemniaczane-*.md"))
        self.assertEqual(len(trashed), 1)  # moved, not destroyed

    def test_rejects_path_traversal_and_unknown_routes(self):
        self.assertEqual(self.request("GET", "/api/recipes/..%2Fsecret")[0], 404)
        self.assertEqual(self.request("GET", "/api/recipes/../serve")[0], 404)
        self.assertEqual(self.request("GET", "/nope")[0], 404)

    def test_requires_json_content_type_for_writes(self):
        status, body = self.request("POST", "/api/recipes", SAMPLE, content_type="text/plain")
        self.assertEqual(status, 400)
        self.assertIn("Content-Type", body["error"])

    def test_device_sync_index_and_raw_files(self):
        _, created = self.request("POST", "/api/recipes", SAMPLE)
        status, index = self.request("GET", "/index.txt")
        self.assertEqual(status, 200)
        digest, name = index.decode().split()
        self.assertEqual(name, "placki-ziemniaczane.md")

        status, raw = self.request("GET", "/recipes/placki-ziemniaczane.md")
        self.assertEqual(status, 200)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)  # the device verifies this
        self.assertEqual(self.request("GET", "/recipes/..%2Fserve.md")[0], 404)

    def test_serves_the_android_app_update(self):
        app = Path(self.tmp.name) / "web"
        (app / "app").mkdir(parents=True)
        (app / "app" / "version.txt").write_text("42\n")
        with unittest.mock.patch.object(serve, "WEB_DIR", app):
            self.assertEqual(self.request("GET", "/app/version.txt"), (200, b"42\n"))
            self.assertEqual(self.request("GET", "/app/eCookBook.apk")[0], 404)  # nothing published yet
            self.assertEqual(self.request("GET", "/app/../serve.py")[0], 404)

    def test_index_skips_trash_and_temp_files(self):
        self.request("POST", "/api/recipes", SAMPLE)
        self.request("DELETE", "/api/recipes/placki-ziemniaczane")
        (Path(self.tmp.name) / ".x.tmp").write_text("half")
        self.assertEqual(self.request("GET", "/index.txt")[1], b"")

    def test_simultaneous_creates_with_same_title_keep_every_recipe(self):
        store = serve.Store(self.tmp.name)
        recipe = serve.validate(SAMPLE)
        with ThreadPoolExecutor(8) as pool:
            names = list(pool.map(lambda _: store.create(recipe), range(8)))
        self.assertEqual(len(set(names)), 8)
        self.assertEqual(len(list(Path(self.tmp.name).glob("*.md"))), 8)
        self.assertEqual(list(Path(self.tmp.name).glob(".*.tmp")), [])  # temp files cleaned up

    def test_rejects_bad_content_length_without_hanging(self):
        for length in ("-1", "abc"):
            with socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=2) as s:
                s.sendall(f"POST /api/recipes HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                          f"Content-Length: {length}\r\n\r\n".encode())
                self.assertIn(b" 400 ", s.recv(200))  # times out instead if the server waits

    def test_serves_the_web_app(self):
        status, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<title>", body)


class ShoppingListTest(ServerCase):
    def op(self, **op):
        status, data = self.request("POST", "/api/shopping", op)
        self.assertEqual(status, 200, data)
        return data["items"]

    def test_add_tick_move_remove_clear(self):
        self.assertEqual(self.request("GET", "/api/shopping"), (200, {"items": []}))
        items = self.op(op="add", items=[{"text": "300 g spaghetti", "recipe": "carbonara", "title": "Carbonara"},
                                         {"text": "4 jajka", "recipe": "carbonara"}, {"text": "  "}])
        self.assertEqual([i["text"] for i in items], ["300 g spaghetti", "4 jajka"])  # blank skipped
        pasta, eggs = (i["id"] for i in items)
        items = self.op(op="add", items=[{"text": "papier do pieczenia"}])
        paper = items[2]["id"]

        items = self.op(op="have", id=eggs, have=True)
        self.assertEqual([i["have"] for i in items], [False, True, False])
        items = self.op(op="move", id=paper, before=pasta)
        self.assertEqual([i["id"] for i in items], [paper, pasta, eggs])
        items = self.op(op="move", id=paper, before=None)  # no "before": to the end
        self.assertEqual([i["id"] for i in items], [pasta, eggs, paper])
        items = self.op(op="remove", id="gone")  # removed by someone else already: no error
        self.assertEqual(len(items), 3)
        items = self.op(op="removeRecipe", recipe="carbonara")
        self.assertEqual([i["id"] for i in items], [paper])
        self.assertEqual(self.op(op="clear"), [])
        self.assertEqual(self.request("GET", "/api/shopping"), (200, {"items": []}))

    def test_edit_changes_only_the_text(self):
        onion, milk = self.op(op="add", items=[{"text": "1 cebula", "recipe": "zurek", "title": "Żurek", "have": True},
                                               {"text": "mleko"}])
        self.assertEqual(self.op(op="edit", id=onion["id"], text=" 4  cebule "), [{**onion, "text": "4 cebule"}, milk])
        self.assertEqual(self.op(op="edit", id=milk["id"], text="  ")[1], milk)  # blank: keep the old text
        self.assertEqual(len(self.op(op="edit", id="gone", text="x")), 2)
        self.assertEqual(self.request("POST", "/api/shopping", {"op": "edit", "id": milk["id"], "text": 5})[0], 400)

    def test_list_is_kept_on_disk_and_out_of_the_reader_sync(self):
        self.op(op="add", items=[{"text": "mleko"}])
        self.assertEqual(serve.ShoppingList(self.tmp.name).items()[0]["text"], "mleko")
        self.assertEqual(self.request("GET", "/index.txt"), (200, b""))

    def test_parallel_ticks_are_all_kept(self):
        # Two people ticking different items at the same moment must not undo each other.
        ids = [i["id"] for i in self.op(op="add", items=[{"text": f"rzecz {n}"} for n in range(20)])]
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda i: self.request("POST", "/api/shopping", {"op": "have", "id": i, "have": True}), ids))
        self.assertTrue(all(i["have"] for i in self.request("GET", "/api/shopping")[1]["items"]))

    def test_bad_operations_are_refused(self):
        for bad in ({"op": "nope"}, {"op": "add", "items": "mleko"}, {"op": "add", "items": [{"text": 5}]}, []):
            self.assertEqual(self.request("POST", "/api/shopping", bad)[0], 400, bad)
        too_many = [{"text": "x"}] * (serve.MAX_SHOPPING_ITEMS + 1)
        self.assertEqual(self.request("POST", "/api/shopping", {"op": "add", "items": too_many})[0], 400)


if __name__ == "__main__":
    unittest.main()
