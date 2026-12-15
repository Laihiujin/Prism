/**
 * 本机 / 局域网私有地址判定。
 *
 * 远程桌面（VNC）只在回环和私有网段上暴露：后端用 Python 的
 * ipaddress.is_private 判定，前端这里必须用同一套规则，否则会出现
 * 「后端给了局域网入口、前端却把整行 UI 丢掉」这种两边不一致的故障。
 */

const LOOPBACK_HOSTS = ["127.0.0.1", "localhost", "::1", "[::1]"]

function isPrivateIPv4(address: string): boolean {
  const match = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(address)
  if (!match) return false
  const octets = match.slice(1).map(Number)
  if (octets.some((octet) => octet > 255)) return false
  const [a, b] = octets
  return (
    a === 10 ||
    (a === 172 && b >= 16 && b <= 31) ||
    (a === 192 && b === 168) ||
    (a === 169 && b === 254) ||
    a === 127
  )
}

export function isLanHost(hostname: string): boolean {
  if (!hostname) return false
  if (LOOPBACK_HOSTS.includes(hostname)) return true
  return isPrivateIPv4(hostname)
}

/** 同一套规则作用于完整 URL；不是合法 http(s) 地址时返回 false。 */
export function isLanUrl(raw: string): boolean {
  try {
    const url = new URL(raw)
    return ["http:", "https:"].includes(url.protocol) && isLanHost(url.hostname)
  } catch {
    return false
  }
}