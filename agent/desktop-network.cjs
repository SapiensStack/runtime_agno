// Keep DNS resolution and connection in one place, including redirect hops.
const http = require('node:http')
const net = require('node:net')
const dns = require('node:dns/promises')
const { once } = require('node:events')

const internal = new net.BlockList()
for (const cidr of [
  '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8',
  '172.16.0.0/12', '192.0.0.0/24', '192.0.2.0/24', '192.88.99.0/24',
  '192.168.0.0/16', '198.18.0.0/15', '198.51.100.0/24', '203.0.113.0/24',
  '224.0.0.0/3',
]) {
  const [ip, bits] = cidr.split('/')
  internal.addSubnet(ip, Number(bits))
}
const global6 = new net.BlockList()
global6.addSubnet('2000::', 3, 'ipv6')
for (const [ip, bits] of [['2001::', 23], ['2001:db8::', 32], ['2002::', 16], ['3fff::', 20]]) {
  internal.addSubnet(ip, bits, 'ipv6')
}
const blocked = new net.BlockList()
blocked.addSubnet('169.254.0.0', 16)
blocked.addSubnet('fe80::', 10, 'ipv6')
blocked.addAddress('fd00:ec2::254', 'ipv6')
blocked.addAddress('100.100.100.200')
blocked.addAddress('168.63.129.16')

function policy(value) {
  const origins = new Set()
  if (value.trim()) {
    for (const entry of value.split(',')) {
      const url = new URL(entry.trim())
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password ||
          url.pathname !== '/' || url.search || url.hash || url.hostname.includes('*'))
        throw Error('Invalid AGNO_DESKTOP_ORIGINS')
      origins.add(url.origin)
    }
  }
  function allowed(url) {
    return /^https?:/.test(url) && (!origins.size || origins.has(new URL(url).origin))
  }

  async function destination(url, lookup = dns.lookup) {
    if (!allowed(url.href) || url.username || url.password) throw Error('Origin denied')
    const host = url.hostname.replace(/^\[|\]$/g, '')
    const records = await lookup(host, { all: true, order: 'ipv4first' })
    for (const { address, family } of records) {
      const type = family === 4 ? 'ipv4' : 'ipv6'
      if (blocked.check(address, type)) continue
      if (!origins.size && (internal.check(address, type) ||
          (family === 6 && !global6.check(address, type)))) continue
      return address
    }
    throw Error('Address denied')
  }

  async function listen() {
    const proxy = http.createServer(async (req, res) => {
      try {
        const url = new URL(req.url)
        if (url.protocol !== 'http:') throw Error()
        const host = await destination(url)
        if (res.destroyed) return
        const headers = { ...req.headers, host: url.host }
        delete headers['proxy-connection']
        delete headers['proxy-authorization']
        const upstream = http.request({
          host, port: url.port || 80, method: req.method, headers,
          path: url.pathname + url.search, agent: false,
        }, response => {
          res.writeHead(response.statusCode, response.headers)
          response.on('error', () => res.destroy())
          response.pipe(res)
        })
        upstream.on('error', () => res.destroy())
        res.on('close', () => upstream.destroy())
        req.pipe(upstream)
      } catch {
        res.destroy()
      }
    })
    proxy.on('connect', async (req, client, head) => {
      client.on('error', () => client.destroy())
      try {
        const url = new URL('https://' + req.url)
        const host = await destination(url)
        if (client.destroyed) return
        const upstream = net.connect({ host, port: Number(url.port || 443) })
        client.on('close', () => upstream.destroy())
        upstream.on('close', () => client.destroy())
        upstream.on('error', () => client.destroy())
        upstream.once('connect', () => {
          client.write('HTTP/1.1 200 Connection Established\r\n\r\n')
          if (head.length) upstream.write(head)
          upstream.pipe(client).pipe(upstream)
        })
      } catch {
        client.end('HTTP/1.1 403 Forbidden\r\n\r\n')
      }
    })
    proxy.listen(0, '127.0.0.1')
    await once(proxy, 'listening')
    return proxy
  }
  return { allowed, destination, listen }
}
module.exports = { policy }
