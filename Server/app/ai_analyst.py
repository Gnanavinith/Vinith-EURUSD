"""
Google Gemini AI Market Analyst & Notification Dispatcher for EUR/USD Forex.
Advisory commentary only — never places orders.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, Optional
import requests

from app.indicators.core import format_price

log = logging.getLogger("ai_analyst")


class GeminiMarketAnalyst:
    def __init__(self):
        self.api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.model = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()
        self.fallback_model = "gemini-2.5-flash-lite"
        self.latest_analysis: Optional[Dict[str, Any]] = None

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _call_gemini(self, prompt: str) -> Optional[str]:
        if not self.is_configured():
            log.warning("GEMINI_API_KEY is not configured.")
            return None

        models_to_try = [self.model, self.fallback_model]
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.3, "maxOutputTokens": 600},
        }

        for model_name in models_to_try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={self.api_key}"
            try:
                res = requests.post(url, json=payload, timeout=12)
                if res.status_code == 200:
                    data = res.json()
                    candidates = data.get("candidates", [])
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        if parts:
                            return parts[0].get("text", "").strip()
                log.warning("Gemini model %s returned status %d: %s", model_name, res.status_code, res.text[:200])
            except Exception as e:
                log.warning("Gemini model %s failed: %s", model_name, e)

        return None

    def analyze_market(
        self,
        symbol: str = "EUR/USD",
        price: float = 1.08500,
        regime: str = "TREND",
        rsi: float = 50.0,
        adx: float = 25.0,
        ema_fast: float = 1.08500,
        ema_slow: float = 1.08450,
        trend_1h: str = "BULLISH",
        score: float = 0.0,
    ) -> Dict[str, Any]:
        p_str = format_price(price, 5)
        f_str = format_price(ema_fast, 5)
        s_str = format_price(ema_slow, 5)

        prompt = (
            f"You are a senior institutional FX quantitative analyst for {symbol}.\n"
            f"Current quantitative market data:\n"
            f"- Pair: {symbol}\n"
            f"- Spot Price: {p_str}\n"
            f"- Market Regime: {regime}\n"
            f"- 15m RSI(14): {rsi:.1f}\n"
            f"- 15m ADX(14): {adx:.1f}\n"
            f"- 15m EMA(9): {f_str} vs EMA(21): {s_str}\n"
            f"- 1h Higher Timeframe Trend: {trend_1h}\n"
            f"- Confluence Score: {score:.0f}/100\n\n"
            f"Provide structured analysis in this exact format:\n"
            f"BIAS: [BULLISH | BEARISH | NEUTRAL]\n"
            f"CONFIDENCE: [e.g. 75%]\n"
            f"KEY_SUPPORT: [5-decimal price e.g. 1.08200]\n"
            f"KEY_RESISTANCE: [5-decimal price e.g. 1.08900]\n"
            f"SUMMARY: [One concise sentence summarizing EUR/USD stance]\n"
            f"INSIGHTS:\n"
            f"- [Bullet 1: Momentum & regime]\n"
            f"- [Bullet 2: Key FX levels / pivots / liquidity]\n"
            f"- [Bullet 3: Session & risk note]\n"
        )

        raw_text = self._call_gemini(prompt)

        bias = "NEUTRAL"
        confidence = "70%"
        key_support = format_price(price - 0.0030, 5)
        key_resistance = format_price(price + 0.0030, 5)
        summary = f"EUR/USD trading at {p_str} in {regime} regime (1h {trend_1h})."
        insights = []

        if raw_text:
            for line in raw_text.splitlines():
                l = line.strip()
                if l.startswith("BIAS:"):
                    bias = l.replace("BIAS:", "").strip().upper()
                elif l.startswith("CONFIDENCE:"):
                    confidence = l.replace("CONFIDENCE:", "").strip()
                elif l.startswith("KEY_SUPPORT:"):
                    key_support = l.replace("KEY_SUPPORT:", "").strip()
                elif l.startswith("KEY_RESISTANCE:"):
                    key_resistance = l.replace("KEY_RESISTANCE:", "").strip()
                elif l.startswith("SUMMARY:"):
                    summary = l.replace("SUMMARY:", "").strip()
                elif l.startswith("- ") or l.startswith("• "):
                    insights.append(l[2:].strip())

        if not insights:
            insights = [
                f"15m regime is {regime} with ADX(14) at {adx:.1f}.",
                f"RSI(14) at {rsi:.1f} reflects {'overbought' if rsi > 70 else 'oversold' if rsi < 30 else 'balanced'} momentum.",
                f"1h higher-timeframe structure bias is {trend_1h}.",
            ]

        analysis = {
            "symbol": symbol,
            "price": round(float(price), 5),
            "regime": regime,
            "bias": bias,
            "confidence": confidence,
            "key_support": key_support,
            "key_resistance": key_resistance,
            "summary": summary,
            "insights": insights,
            "raw_text": raw_text or summary,
            "timestamp": int(time.time()),
            "iso_time": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            "model": self.model,
        }

        self.latest_analysis = analysis
        return analysis

    def format_for_messenger(self, analysis: Dict[str, Any]) -> str:
        bias_emoji = "🟢" if "BULL" in analysis.get("bias", "") else "🔴" if "BEAR" in analysis.get("bias", "") else "🟡"
        insights_str = "\n".join([f"• {i}" for i in analysis.get("insights", [])])
        return (
            f"🤖 EUR/USD AI MARKET INTELLIGENCE\n\n"
            f"Pair: {analysis.get('symbol')} ({format_price(analysis.get('price', 0.0), 5)})\n"
            f"Stance: {bias_emoji} {analysis.get('bias')} ({analysis.get('confidence')})\n"
            f"Regime: {analysis.get('regime')}\n"
            f"Levels: Supp {analysis.get('key_support')} | Res {analysis.get('key_resistance')}\n\n"
            f"Summary: {analysis.get('summary')}\n\n"
            f"Key Insights:\n{insights_str}\n\n"
            f"{analysis.get('iso_time')}"
        )

    def dispatch_notifications(self, analysis: Dict[str, Any]) -> Dict[str, Any]:
        msg = self.format_for_messenger(analysis)
        results: Dict[str, Any] = {"telegram": False, "details": {}}
        try:
            from app.telegram import telegram_notifier
            tg_ok, tg_detail = telegram_notifier.send_message(msg)
            results["telegram"] = tg_ok
            results["details"]["telegram"] = tg_detail
        except Exception as e:
            results["details"]["telegram"] = str(e)
        return results


ai_analyst = GeminiMarketAnalyst()
