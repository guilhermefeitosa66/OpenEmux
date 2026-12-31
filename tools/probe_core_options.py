"""Print the core options a libretro core declares, as JSON.

Usage: python3 -I probe_core_options.py /path/to/core_libretro.so

Loads the core in this process, hands it an environment callback and records
what it declares through SET_VARIABLES / SET_CORE_OPTIONS(_INTL) /
SET_CORE_OPTIONS_V2(_INTL). Nothing else of the core runs except
retro_set_environment and retro_init.
"""

import ctypes
import json
import sys

MAX_VALUES = 128
GET_CORE_OPTIONS_VERSION = 52
SET_VARIABLES = 16
SET_CORE_OPTIONS = 53
SET_CORE_OPTIONS_INTL = 54
SET_CORE_OPTIONS_V2 = 67
SET_CORE_OPTIONS_V2_INTL = 68


class Value(ctypes.Structure):
    _fields_ = [("value", ctypes.c_char_p), ("label", ctypes.c_char_p)]


class DefV1(ctypes.Structure):
    _fields_ = [
        ("key", ctypes.c_char_p), ("desc", ctypes.c_char_p), ("info", ctypes.c_char_p),
        ("values", Value * MAX_VALUES), ("default_value", ctypes.c_char_p),
    ]


class IntlV1(ctypes.Structure):
    _fields_ = [("us", ctypes.POINTER(DefV1)), ("local", ctypes.POINTER(DefV1))]


class DefV2(ctypes.Structure):
    _fields_ = [
        ("key", ctypes.c_char_p), ("desc", ctypes.c_char_p), ("desc_categorized", ctypes.c_char_p),
        ("info", ctypes.c_char_p), ("info_categorized", ctypes.c_char_p), ("category_key", ctypes.c_char_p),
        ("values", Value * MAX_VALUES), ("default_value", ctypes.c_char_p),
    ]


class OptsV2(ctypes.Structure):
    _fields_ = [("categories", ctypes.c_void_p), ("definitions", ctypes.POINTER(DefV2))]


class IntlV2(ctypes.Structure):
    _fields_ = [("us", ctypes.POINTER(OptsV2)), ("local", ctypes.POINTER(OptsV2))]


class Var(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char_p), ("value", ctypes.c_char_p)]


def s(b):
    return b.decode("utf-8", "replace") if b else None


found = {}


def take_defs(ptr):
    i = 0
    while ptr[i].key:
        d = ptr[i]
        values = []
        for v in d.values:
            if not v.value:
                break
            values.append([s(v.value), s(v.label)])
        found[s(d.key)] = {
            "desc": s(d.desc), "info": s(d.info), "values": values,
            "default": s(d.default_value) or (values[0][0] if values else None),
        }
        i += 1


CB = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_uint, ctypes.c_void_p)


def env(cmd, data):
    cmd &= 0xFFFF  # strip RETRO_ENVIRONMENT_EXPERIMENTAL / PRIVATE
    try:
        if cmd == GET_CORE_OPTIONS_VERSION:
            ctypes.cast(data, ctypes.POINTER(ctypes.c_uint))[0] = 2
            return True
        if cmd == SET_CORE_OPTIONS_V2:
            take_defs(ctypes.cast(data, ctypes.POINTER(OptsV2))[0].definitions)
            return True
        if cmd == SET_CORE_OPTIONS_V2_INTL:
            take_defs(ctypes.cast(data, ctypes.POINTER(IntlV2))[0].us[0].definitions)
            return True
        if cmd == SET_CORE_OPTIONS:
            take_defs(ctypes.cast(data, ctypes.POINTER(DefV1)))
            return True
        if cmd == SET_CORE_OPTIONS_INTL:
            take_defs(ctypes.cast(data, ctypes.POINTER(IntlV1))[0].us)
            return True
        if cmd == SET_VARIABLES:
            p = ctypes.cast(data, ctypes.POINTER(Var))
            i = 0
            while p[i].key:
                desc, _, vals = s(p[i].value).partition("; ")
                values = [[v, None] for v in vals.split("|")]
                found[s(p[i].key)] = {"desc": desc, "info": None, "values": values, "default": values[0][0]}
                i += 1
            return True
    except Exception as exc:  # noqa: BLE001
        print(f"probe error on cmd {cmd}: {exc}", file=sys.stderr)
    return False


def main(path):
    lib = ctypes.CDLL(path)
    cb = CB(env)
    lib.retro_set_environment(cb)
    if not found:
        lib.retro_init()
    json.dump(found, sys.stdout, indent=1, sort_keys=True)


if __name__ == "__main__":
    main(sys.argv[1])
