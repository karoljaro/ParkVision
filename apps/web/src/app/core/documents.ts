/** Preserve valid UTF-8 bytes (including CRLF/BOM); reject replacement decoding. */
export function decodeDocument(bytes: Uint8Array): string {
  return new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
}
export async function readDocument(file: File, maximumBytes: number): Promise<string> {
  if (file.size > maximumBytes)
    throw new Error('The selected document exceeds the API size limit.');
  return decodeDocument(new Uint8Array(await file.arrayBuffer()));
}
