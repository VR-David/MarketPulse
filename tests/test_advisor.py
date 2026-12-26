import io
import json
import unittest
from unittest.mock import patch

from advisor import advise


def product(sku, *flags, growth=False):
    return dict(sku=sku, name="Секретное название", flags=list(flags), growth=growth,
                orders=10, change=-50, cover=0 if "sold_out" in flags else 20,
                drr=8, ads=800)


def completion(content, reason="stop"):
    response = {
        "choices": [{"finish_reason": reason, "message": {"content": content}}],
        "usage": {"prompt_tokens": 420, "completion_tokens": 15, "total_tokens": 435},
    }
    return io.BytesIO(json.dumps(response).encode())


@patch("advisor.urlopen")
class TestAdvisor(unittest.TestCase):
    items = [product("PRIVATE-1", "sold_out", "drop"), product("PRIVATE-2", "drop")]

    def test_local_priorities(self, http):
        result = advise(self.items + [product("BOX", growth=True), product("AD", "drop", "ad_waste")])
        self.assertEqual(result["mode"], "rules")
        self.assertIn("поставка", result["actions"]["PRIVATE-1"])
        self.assertIn("место товара в поиске", result["actions"]["PRIVATE-2"])
        self.assertIn("прибыль с продажи", result["actions"]["BOX"])
        self.assertIn("заказы попали в отчёт", result["actions"]["AD"])
        self.assertEqual(advise([], "test")["actions"], {})
        http.assert_not_called()

    def test_anonymous_single_request(self, http):
        http.return_value = completion('{"1":0,"0":1}')
        result = advise(self.items, "test")
        self.assertEqual(result["mode"], "ai")
        self.assertIn("привезти его раньше", result["actions"]["PRIVATE-1"])
        self.assertEqual(result["usage"], {"prompt_tokens": 420, "completion_tokens": 15})
        http.assert_called_once()
        request = json.loads(http.call_args.args[0].data)
        self.assertFalse(request["store"])
        content = request["messages"][1]["content"]
        self.assertNotIn("PRIVATE", content)
        self.assertNotIn("Секретное", content)

    def test_refuse_whole_batch_on_invalid_response(self, http):
        local = advise(self.items)["actions"]
        for bad in ('{"0":1}', '{"0":1,"1":-1}', '{"0":1,"1":true}', '{"0":1,"1":2}',
                    '{"0":1,"1":0,"1":1}', '{"0":1,"1":0,"reason":"скидка"}', 'не JSON'):
            with self.subTest(bad=bad):
                http.return_value = completion(bad)
                result = advise(self.items, "test")
                self.assertEqual(result["mode"], "fallback")
                self.assertEqual(result["actions"], local)
        http.return_value = completion('{"0":1,"1":0}', reason="length")
        self.assertEqual(advise(self.items, "test")["mode"], "fallback")
        http.side_effect = TimeoutError()
        self.assertEqual(advise(self.items, "test")["actions"], local)

    def test_batch_limit(self, http):
        items = [product(str(i), "drop") for i in range(16)]
        http.return_value = completion(json.dumps({str(i): 1 for i in range(15)}))
        result = advise(items, "test")
        self.assertEqual(result["mode"], "ai")
        self.assertEqual(len(result["actions"]), 16)
        self.assertIn("место товара в поиске", result["actions"]["15"])
        self.assertEqual(len(json.loads(json.loads(http.call_args.args[0].data)["messages"][1]["content"])), 15)
