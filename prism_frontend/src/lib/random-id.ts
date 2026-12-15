/**
 * Client-side unique id.
 *
 * `crypto.randomUUID()` only exists in secure contexts (HTTPS, or localhost).
 * Prism is routinely opened over a LAN address such as `http://192.168.1.20:3000`,
 * where the method is undefined and calling it throws — that broke creating a
 * material preset from the library. Prefer the native API and fall back to
 * `getRandomValues` (available in any context) so ids stay collision-resistant.
 */
export function randomId(): string {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
        return crypto.randomUUID()
    }
    const bytes = new Uint8Array(16)
    if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
        crypto.getRandomValues(bytes)
    } else {
        for (let index = 0; index < bytes.length; index += 1) {
            bytes[index] = Math.floor(Math.random() * 256)
        }
    }
    // RFC 4122 version 4 layout.
    bytes[6] = (bytes[6] & 0x0f) | 0x40
    bytes[8] = (bytes[8] & 0x3f) | 0x80
    const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("")
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}