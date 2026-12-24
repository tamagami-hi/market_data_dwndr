"""Nightly 1-minute candles from Dhan, written as the day files StrategySpace reads.

A job of its own (docs/40-historical/dhan-candles-plan.md): it runs in its own container
and imports nothing from live capture, the Kite login or the old Kite historical library.
"""
