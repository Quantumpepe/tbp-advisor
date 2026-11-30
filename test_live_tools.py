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
            {"results": ["0x6000", owner, "0x64", "0x2", "0x19", "0x0", "0x64", "0x5a", "0x0"]}
        ]) as rpc:
            result = t.chain_state("polygon", t.TBP)
            self.assertEqual(result["block"], 291)
            self.assertEqual(result["total_supply_tokens"], "1.00")
            self.assertEqual(result["owner_call"], "0x" + "0"*40)
            self.assertEqual(result["configured_tbp_lp"]["dead_plus_zero_percent"], "90.0000")
            self.assertEqual(result["token_burn_addresses"]["outside_these_addresses_tokens"], "0.75")
            self.assertTrue(all(args[-1] == "0x123" for _, args in rpc.call_args.args[1]))

    def test_missing_fields_unknown(self):
        with patch.object(t, "rpc", side_effect=[{"results":["0x123"]}, {"results":[None,None,None,None,None,None]}]):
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
            self.assertEqual(t.market_data("polygon",other)["top_pairs"][0]["price_usd"],"5")

    def test_missing_security_record(self):
        with patch.object(t,"request_json",return_value={"code":1,"result":{}}):
            self.assertIn("error",t.security_data("polygon",t.TBP))

    def test_tbp_market_gecko_and_dex_fallback(self):
        gecko = {"data":{"attributes":{"address":t.TBP_PAIR,"base_token_price_usd":"0.00001","reserve_in_usd":"123","volume_usd":{"h24":"0"}},"relationships":{"base_token":{"data":{"id":"polygon_pos_"+t.TBP}}}}}
        dex = {"pair":{"pairAddress":t.TBP_PAIR,"chainId":"polygon","baseToken":{"address":t.TBP},"priceUsd":"0.00002","marketCap":900,"fdv":1000}}
        def provider(url, **kwargs):
            return gecko if "geckoterminal" in url else dex
        with patch.object(t,"request_json",side_effect=provider):
            out=t.market_data("polygon",t.TBP)
            self.assertEqual(out["price_usd"],"0.00001")
            self.assertEqual(out["volume_24h_usd"],"0")
            self.assertEqual(out["market_cap_reported"],"900")
            self.assertIn("geckoterminal",out["field_sources"]["price_usd"])
            self.assertIn("dexscreener",out["field_sources"]["market_cap_reported"])

    def test_rpc_single_fallback(self):
        def provider(url, payload=None):
            if isinstance(payload,list):
                return {"error":"batch unsupported"}
            return {"id":payload["id"],"result":"0x89" if payload["id"] == 0 else "0x123"}
        with patch.object(t,"request_json",side_effect=provider):
            self.assertEqual(t.rpc("polygon",[("eth_blockNumber",[])])["results"],["0x123"])

    def test_evidence_distinguishes_missing_and_unknown(self):
        data={"checked_at_utc":"2026-11-30","data":{"on_chain":{"source":"RPC","block":123,"owner_call":None,"token_burn_addresses":{"outside_these_addresses_tokens":"175"}},"verified_source":{"source":"Sourcify","error":"not found"},"market":{"price_usd":None}}}
        out=t.evidence_footer(data,german=True)
        self.assertIn("Block: 123",out)
        self.assertIn("owner(): nicht ermittelt",out)
        self.assertIn("nicht Circulating Supply",out)
        self.assertIn("kein Quelltext erhalten",out)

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
