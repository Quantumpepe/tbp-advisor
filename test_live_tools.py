import unittest
from unittest.mock import patch, MagicMock
import live_tools as t
import server

class LiveToolsTests(unittest.TestCase):
    def test_invalid_arguments_never_call_network(self):
        with patch.object(t, "request_json") as req:
            for args in (None, {}, {"chain": []}, {"chain": "unknown"}, {"chain": "polygon", "address": "https://example.org"}):
                self.assertIn("error", t.execute_tool("inspect_token", args))
            req.assert_not_called()

    def test_exact_supply(self):
        self.assertEqual(t.token_amount(123456789012345678901234567890, 18), "123456789012.345678901234567890")

    def test_chain_mismatch(self):
        with patch.object(t, "request_json", return_value=[{"id": 0, "result": "0x1"}]):
            self.assertIn("error", t.rpc("polygon", []))

    def test_pinned_block_and_lp(self):
        owner = "0x" + "0"*64
        with patch.object(t, "rpc", side_effect=[
            {"results": ["0x123"]},
            {"results": ["0x6000", owner, "0x64", "0x2", "0x64", "0x5a", "0x0"]}
        ]) as rpc:
            result = t.chain_state("polygon", t.TBP)
            self.assertEqual(result["block"], 291)
            self.assertEqual(result["total_supply_tokens"], "1.00")
            self.assertEqual(result["owner_call"], "0x" + "0"*40)
            self.assertEqual(result["configured_tbp_lp"]["dead_plus_zero_percent"], "90.0000")
            self.assertTrue(all(args[-1] == "0x123" for _, args in rpc.call_args.args[1]))

    def test_missing_fields_unknown(self):
        with patch.object(t, "rpc", side_effect=[{"results":["0x123"]}, {"results":[None,None,None,None]}]):
            result = t.chain_state("base", t.TBP)
            self.assertIsNone(result["owner_call"])
            self.assertIsNone(result["contract_has_bytecode"])

    def test_cache(self):
        t.CACHE.clear()
        with patch.object(t, "market_data", return_value={"top_pairs":[]}) as data:
            args={"chain":"polygon","address":t.TBP}
            self.assertEqual(t.execute_tool("get_token_market", args)["chain_id"],137)
            self.assertTrue(t.execute_tool("get_token_market", args)["cached"])
            data.assert_called_once()

    def test_market_does_not_use_quote_token_price(self):
        other="0x"+"1"*40
        with patch.object(t,"request_json",return_value=[
            {"chainId":"polygon","baseToken":{"address":other},"quoteToken":{"address":t.TBP},"priceUsd":"5"},
            {"chainId":"polygon","baseToken":{"address":t.TBP},"priceUsd":"0.01"}
        ]):
            self.assertEqual(t.market_data("polygon",t.TBP)["top_pairs"][0]["price_usd"],"0.01")

    def test_missing_security_record(self):
        with patch.object(t,"request_json",return_value={"code":1,"result":{}}):
            self.assertIn("error",t.security_data("polygon",t.TBP))

    def test_tool_round_trip(self):
        first=MagicMock()
        first.tool_calls=[MagicMock(id="check1",function=MagicMock(name="unused"))]
        first.tool_calls[0].function.name="inspect_token"
        first.tool_calls[0].function.arguments='{"chain":"polygon","address":"'+t.TBP+'"}'
        first.model_dump.return_value={"role":"assistant","content":None,"tool_calls":[{"id":"check1","type":"function","function":{"name":"inspect_token","arguments":first.tool_calls[0].function.arguments}}]}
        second=MagicMock(content="Checked block 123")
        client=MagicMock()
        client.chat.completions.create.side_effect=[MagicMock(choices=[MagicMock(message=first)]),MagicMock(choices=[MagicMock(message=second)])]
        with patch.object(server,"OPENAI_API_KEY","test"), patch("openai.OpenAI",return_value=client), patch.object(server,"execute_live_tool",return_value={"block":123}) as execute:
            self.assertEqual(server.call_openai("Check TBP contract",[]),"Checked block 123")
            execute.assert_called_once()
            self.assertEqual(client.chat.completions.create.call_count,2)
            self.assertEqual(client.chat.completions.create.call_args.kwargs["messages"][-1]["role"],"tool")

if __name__ == "__main__":
    unittest.main()
