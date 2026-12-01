#!/usr/bin/env python3
"""Write effect/manifest_N.json for CUSTOMIR1..3 (one kernel, three fixed effects, three IR files)."""
import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
import bake_tables as bt

ROOT = os.path.join(os.path.dirname(__file__), '..')
IDS = {1: '0900A002', 2: '0900A003', 3: '0900A004'}   # group 09 = SFX on the MS-60B+ (with LoopRoll, BPM), author range a000-a03f

for n, eid in IDS.items():
    m = {
        "name": f"CustomIR{n}",
        "filename": f"MBCSTIR{n}",
        "author": "matheusbrasil",
        "id": eid,
        "allow_any_id": True,
        "version": "1.00",
        "display": f"CUSTOM IR{n}",
        "badge": f"C{n}",
        "description": (f"Custom IR cabinet {n}: plays the user impulse response MBCSTIR{n}.ZIR (1,536 taps, made with "
                        "irconv.py) with the MS-80IR+ IR controls. Put it after the amp; one per patch."),
        "kernel": "customir.c",
        "scaffold": "cleanroom",
        "kernel_section": "text",
        "opt_level": 3,
        "opt_for_space": None,
        "allow_stack": True,
        "state_bytes": 64,
        "dspload": 68,
        "info_word0": 0x80,
        "const_blob": {"symbol": "cir_tables", "words": 1923, "init": "tables.bin"},
        "params": [
            {"name": "LO", "max": 100, "default": 50,
             "explanation": "Low shelf at 80 Hz, -15 dB at 0, flat at 50, +15 dB at 100 (MS-80IR+ LO)."},
            {"name": "HI", "max": 100, "default": 50,
             "explanation": "Below 50: cut around 3.2 kHz down to -15 dB. Above 50: high shelf from 4 kHz up to "
                            "+12.5 dB. Flat at 50 (MS-80IR+ HI)."},
            {"name": "BAL", "values": [bt.bal_label(v) for v in range(201)], "default": 200,
             "explanation": "IR/dry balance. +100: IR only. 0: dry only. Minus side: IR with inverted polarity "
                            "against the dry signal (MS-80IR+ BAL)."},
            {"name": "VOL", "values": [bt.vol_label(v) for v in range(511)], "default": 270,
             "explanation": "Output level in dB, -60 to +6, default -18 dB to match unnormalised IRs (MS-80IR+ VOL)."},
        ],
    }
    p = os.path.join(ROOT, 'effect', f'manifest_{n}.json')
    json.dump(m, open(p, 'w'), indent=2)
    print(p)
