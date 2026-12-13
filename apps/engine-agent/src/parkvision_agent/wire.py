"""Strict incoming safety frames; no silent singular/oneof last-wins parsing."""

from .files import SafetyError


def parse(cls, raw, *, limit=65536):
    if len(raw) > limit:
        raise SafetyError("response_size")

    def varint(raw, pos):
        value = 0
        start = pos
        for shift in range(0, 70, 7):
            if pos >= len(raw):
                raise SafetyError("truncated_wire")
            byte = raw[pos]
            pos += 1
            value |= (byte & 127) << shift
            if not byte & 128:
                if value >= 2**64 or pos - start > 1 and byte == 0:
                    raise SafetyError("noncanonical_varint")
                return value, pos
        raise SafetyError("wire_varint")

    def validate(descriptor, data, depth=0):
        if depth > 16:
            raise SafetyError("wire_depth")
        pos = 0
        seen = set()
        oneofs = set()
        while pos < len(data):
            tag, pos = varint(data, pos)
            number, kind = tag >> 3, tag & 7
            field = descriptor.fields_by_number.get(number)
            if field is None:
                raise SafetyError("unknown_safety_field")
            expected = (
                2
                if field.type in (9, 11, 12)
                else (
                    1
                    if field.type in (1, 6, 16)
                    else (5 if field.type in (2, 7, 15) else 0)
                )
            )
            if kind != expected:
                raise SafetyError("wire_field_type")
            if not field.is_repeated and number in seen:
                raise SafetyError("duplicate_wire_field")
            if field.containing_oneof is not None:
                name = field.containing_oneof.name
                if name in oneofs:
                    raise SafetyError("duplicate_wire_oneof")
                oneofs.add(name)
            seen.add(number)
            if kind == 0:
                value, pos = varint(data, pos)
                if field.type == 14 and value not in field.enum_type.values_by_number:
                    raise SafetyError("unknown_enum")
                if field.type == 8 and value not in (0, 1):
                    raise SafetyError("wire_bool")
            elif kind in (1, 5):
                pos += 8 if kind == 1 else 4
            else:
                size, pos = varint(data, pos)
                end = pos + size
                if end > len(data):
                    raise SafetyError("truncated_wire")
                if field.type == 11:
                    validate(field.message_type, data[pos:end], depth + 1)
                pos = end
            if pos > len(data):
                raise SafetyError("truncated_wire")

    validate(cls.DESCRIPTOR, raw)
    return cls.FromString(raw)
