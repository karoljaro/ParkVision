import { describe, expect, it } from 'vitest';
import { decodeDocument, readDocument } from './documents';

describe('Exact document import boundary', () => {
  it('preserves CRLF, trailing whitespace and scalar Unicode without normalization', () => {
    const text = '{\r\n"label":"Żółć / e\u0301"\r\n}\r\n ';
    expect(decodeDocument(new TextEncoder().encode(text))).toBe(text);
  });
  it('does not silently remove a BOM before the backend can validate original bytes', () => {
    expect(decodeDocument(new Uint8Array([0xef, 0xbb, 0xbf, 0x7b, 0x7d]))).toBe('\ufeff{}');
  });
  it('rejects invalid UTF-8 instead of changing the source hash through replacement', () => {
    expect(() => decodeDocument(new Uint8Array([0x7b, 0x22, 0xff, 0x22, 0x7d]))).toThrow();
  });
  it('rejects an oversized document before reading it', async () => {
    let read = false;
    const file = {
      size: 5,
      arrayBuffer: async () => {
        read = true;
        return new ArrayBuffer(0);
      },
    } as File;
    await expect(readDocument(file, 4)).rejects.toThrow('size limit');
    expect(read).toBe(false);
  });
});
