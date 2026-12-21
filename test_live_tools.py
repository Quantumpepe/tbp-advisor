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

    def test_pinned_block_and_v3_position(self):
        def word(n):
            return format(n, "064x")
        def addr(a):
            return "0x" + a[2:].zfill(64)
        other = "0x" + "1"*40
        factory = "0x" + "2"*40
        position = "0x" + "".join([word(0), word(0), other[2:].zfill(64), t.TBP[2:].zfill(64), word(3000), word(0), word(0), word(100), word(0), word(0), word(0), word(0)])
        receipt = {"status":"0x1", "logs":[{"address":t.TBP_NFT_MANAGER,"topics":["0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",addr(other),addr(t.DEAD),"0x"+word(t.TBP_NFT_ID)]}]}
        values = [addr(t.DEAD),position,addr(other),addr(t.TBP),"0x"+word(3000),addr(factory),addr(factory),"0x64",receipt]
        with patch.object(t,"rpc",side_effect=[{"results":["0x123"]},{"results":["0x6000",addr(t.ZERO),"0x64","0x2","0x19","0x0"]+values}]) as rpc:
            out=t.chain_state("polygon",t.TBP)
            self.assertEqual(out["block"],291)
            self.assertEqual(out["token_burn_addresses"]["outside_these_addresses_tokens"],"0.75")
            lp=out["configured_tbp_lp"]
            self.assertTrue(lp["position_at_dead_with_liquidity"])
            self.assertTrue(lp["historical_transfer_to_dead_verified"])
            self.assertNotIn("dead_plus_zero_percent",lp)
            self.assertTrue(all(args[-1]=="0x123" for method,args in rpc.call_args.args[1] if method!="eth_getTransactionReceipt"))
        values[5]=addr(other)
        self.assertFalse(t.v3_position_evidence(values)["position_at_dead_with_liquidity"])
        self.assertIsNone(t.v3_position_evidence([])["position_at_dead_with_liquidity"])

    def test_valuation_keeps_circulating_unknown(self):
        state={"total_supply_tokens":"200","token_burn_addresses":{"outside_these_addresses_tokens":"175"}}
        with patch.object(t,"chain_state",return_value=state), patch.object(t,"market_data",return_value={"price_usd":"0.1","fdv_reported":"17.5"}), patch.object(t,"security_data",return_value={}), patch.object(t,"verified_source",return_value={"abi_functions":["mint","transfer"]}):
            out=t.inspect_token("polygon",t.TBP)
            self.assertEqual(out["calculated_valuations"]["total_supply_times_price_usd"],"20.00")
            self.assertEqual(out["calculated_valuations"]["outside_burn_addresses_times_price_usd"],"17.50")
            self.assertIsNone(out["calculated_valuations"]["circulating_market_cap_usd"])
            self.assertEqual(out["verified_source"]["abi_privileged_function_candidates"],["mint"])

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
        with patch.object(server,"OPENAI_MODEL","gpt-4o-mini"), patch.object(server,"OPENAI_API_KEY","test"), patch("openai.OpenAI",return_value=client), patch.object(server,"execute_live_tool",return_value={"block":123}) as execute:
            self.assertEqual(server.call_openai("Check TBP contract",[]),"Checked block 123")
            execute.assert_called_once()
            self.assertEqual(client.chat.completions.create.call_count,2)
            self.assertEqual(client.chat.completions.create.call_args.kwargs["messages"][-1]["role"],"tool")


    def test_luna_normal_answer_and_privacy(self):
        client=MagicMock()
        client.responses.create.return_value=MagicMock(status="completed", output=[], output_text="Hello!")
        with patch.object(server,"OPENAI_MODEL","gpt-6-luna"), patch.object(server,"OPENAI_API_KEY","test"), patch("openai.OpenAI",return_value=client):
            self.assertEqual(server.call_openai("Hello",[]),"Hello!")
        args=client.responses.create.call_args.kwargs
        self.assertEqual(args["reasoning"],{"effort":"none"})
        self.assertFalse(args["store"])
        self.assertFalse(args["parallel_tool_calls"])
        self.assertTrue(args["tools"][0]["strict"])

    def test_luna_tool_round_trip(self):
        call=MagicMock(type="function_call",call_id="call1",arguments='{"chain":"polygon","address":"'+t.TBP+'"}')
        call.name="inspect_token"
        call.model_dump.return_value={"type":"function_call","call_id":"call1","name":"inspect_token","arguments":call.arguments}
        reason=MagicMock(type="reasoning")
        reason.model_dump.return_value={"type":"reasoning","encrypted_content":"opaque","summary":[]}
        client=MagicMock()
        client.responses.create.side_effect=[MagicMock(status="completed",output=[reason,call]),MagicMock(status="completed",output=[],output_text="Checked block 123")]
        with patch.object(server,"OPENAI_MODEL","gpt-6-luna"), patch.object(server,"OPENAI_API_KEY","test"), patch("openai.OpenAI",return_value=client), patch.object(server,"execute_live_tool",return_value={"block":123}) as execute:
            self.assertEqual(server.call_openai("Check TBP contract",[]),"Checked block 123")
            execute.assert_called_once()
        args=client.responses.create.call_args.kwargs
        self.assertEqual(args["reasoning"],{"effort":"medium"})
        self.assertEqual(args["tool_choice"],"none")
        self.assertEqual(args["input"][-1]["call_id"],"call1")
        self.assertEqual(args["input"][-3]["encrypted_content"],"opaque")

    def test_luna_incomplete_is_not_an_answer(self):
        client=MagicMock()
        client.responses.create.return_value=MagicMock(status="incomplete", output=[],output_text="partial")
        with patch.object(server,"OPENAI_MODEL","gpt-6-luna"), patch.object(server,"OPENAI_API_KEY","test"), patch("openai.OpenAI",return_value=client):
            self.assertIsNone(server.call_openai("Hi",[]))

    def test_reasoning_levels(self):
        for question, effort in [("Hallo","none"),("Warum ist das so?","low"),("Pruefe Smart Contract","medium"),("Sicherheitsanalyse","medium")]:
            self.assertEqual(server._reasoning_effort(question),effort)

if __name__ == "__main__":
    unittest.main()
