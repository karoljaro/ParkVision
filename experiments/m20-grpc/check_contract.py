"""Conservative descriptor compatibility gate for this single proto package."""

import argparse, json, pathlib
from google.protobuf import descriptor_pb2 as d


def model(raw):
    fs = d.FileDescriptorSet.FromString(raw)
    result = {"messages": {}, "enums": {}, "services": {}}

    def message(m, name):
        result["messages"][name] = {
            "fields": {
                str(f.number): {
                    "name": f.name,
                    "type": f.type,
                    "type_name": f.type_name,
                    "label": f.label,
                    "optional": f.proto3_optional,
                    "oneof": (
                        m.oneof_decl[f.oneof_index].name
                        if f.HasField("oneof_index")
                        else None
                    ),
                }
                for f in m.field
            },
            "reserved_names": list(m.reserved_name),
            "reserved_ranges": [[r.start, r.end] for r in m.reserved_range],
        }
        for n in m.nested_type:
            message(n, name + "." + n.name)
        for e in m.enum_type:
            enum(e, name + "." + e.name)

    def enum(e, name):
        result["enums"][name] = {
            "values": {v.name: v.number for v in e.value},
            "reserved_names": list(e.reserved_name),
            "reserved_ranges": [[r.start, r.end] for r in e.reserved_range],
        }

    for f in fs.file:
        if f.name != "integration.proto":
            continue
        for m in f.message_type:
            message(m, f.package + "." + m.name)
        for e in f.enum_type:
            enum(e, f.package + "." + e.name)
        for s in f.service:
            result["services"][f.package + "." + s.name] = {
                m.name: [
                    m.input_type,
                    m.output_type,
                    m.client_streaming,
                    m.server_streaming,
                ]
                for m in s.method
            }
    return result


def check(old, new):
    errors = []
    for name, m in old["messages"].items():
        n = new["messages"].get(name)
        if n is None:
            errors.append("message removed " + name)
            continue
        for number, f in m["fields"].items():
            if number not in n["fields"]:
                if f["name"] not in n["reserved_names"] or not any(
                    a <= int(number) < b for a, b in n["reserved_ranges"]
                ):
                    errors.append(
                        "field removed without reservation " + name + "." + f["name"]
                    )
            elif n["fields"][number] != f:
                errors.append("field changed " + name + "." + f["name"])
        for number, f in n["fields"].items():
            if number not in m["fields"] and (
                f["name"] in m["reserved_names"]
                or any(a <= int(number) < b for a, b in m["reserved_ranges"])
            ):
                errors.append("reserved field reused " + name + "." + f["name"])
        if not set(m["reserved_names"]).issubset(n["reserved_names"]) or not all(
            r in n["reserved_ranges"] for r in m["reserved_ranges"]
        ):
            errors.append("reservation removed " + name)
    for name, e in old["enums"].items():
        n = new["enums"].get(name)
        if n is None:
            errors.append("enum removed " + name)
            continue
        for v, num in e["values"].items():
            if v not in n["values"]:
                if v not in n["reserved_names"] or not any(
                    a <= num <= b for a, b in n["reserved_ranges"]
                ):
                    errors.append("enum removed without reservation " + name + "." + v)
            elif n["values"][v] != num:
                errors.append("enum renumbered " + name + "." + v)
        for v, num in n["values"].items():
            if v not in e["values"] and (
                v in e["reserved_names"]
                or any(a <= num <= b for a, b in e["reserved_ranges"])
                or num in e["values"].values()
            ):
                errors.append("enum value reused " + name + "." + v)
        if not set(e["reserved_names"]).issubset(n["reserved_names"]) or not all(
            r in n["reserved_ranges"] for r in e["reserved_ranges"]
        ):
            errors.append("enum reservation removed " + name)
    for name, methods in old["services"].items():
        for method, signature in methods.items():
            if new["services"].get(name, {}).get(method) != signature:
                errors.append("RPC changed/removed " + name + "." + method)
    return errors


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--descriptor", required=True)
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    current = model(pathlib.Path(a.descriptor).read_bytes())
    baseline = pathlib.Path(a.baseline)
    if a.record:
        baseline.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n")
    else:
        errors = check(json.loads(baseline.read_text()), current)
        if errors:
            raise SystemExit("\n".join(errors))
    if a.self_test:
        import copy

        tests = []
        for mode in ["type", "removed", "rpc", "enum", "reserved_reuse"]:
            old = copy.deepcopy(current)
            new = copy.deepcopy(current)
            name = next(iter(new["messages"]))
            fields = new["messages"][name]["fields"]
            num = next(iter(fields))
            if mode == "type":
                fields[num]["type"] = 999
            if mode == "removed":
                fields.pop(num)
            if mode == "rpc":
                new["services"].clear()
            if mode == "enum":
                next(iter(new["enums"].values()))["values"]["NEW"] = 0
            if mode == "reserved_reuse":
                old["messages"][name]["fields"].pop(num)
                old["messages"][name]["reserved_ranges"].append(
                    [int(num), int(num) + 1]
                )
                old["messages"][name]["reserved_names"].append(fields[num]["name"])
            assert check(old, new), mode
            tests.append(mode)
        assert not check(current, current)
        print(json.dumps({"status": "PASS", "negative_controls_rejected": tests}))
    else:
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "messages": len(current["messages"]),
                    "enums": len(current["enums"]),
                    "services": len(current["services"]),
                }
            )
        )
