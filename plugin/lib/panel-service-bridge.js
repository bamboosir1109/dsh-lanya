import { createServer } from 'node:http'

// Desktop chooses a private web port at startup. Keep the local panel's
// two supervisor calls independent of that port and of the web login.
const loopback = '127.0.0.1'
const prefix = '/dsh-lanya/api/'

export async function panelServiceSnapshot(supervisor) {
  const [api, works] = await Promise.all(['api', 'works'].map(role => supervisor.status(role)))
  return { ok: true, services: { api, works } }
}

export function startPanelServiceBridge(supervisor, { port = 19387, onError = () => {} } = {}) {
  const server = createServer({ maxHeaderSize: 4096, requestTimeout: 5000, headersTimeout: 5000 }, async (req, res) => {
    const send = (code, data = { ok: false }) => {
      res.writeHead(code, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff', Connection: 'close' })
      res.end(JSON.stringify(data))
    }
    const h = req.headers
    if (req.socket.remoteAddress !== loopback || h.host !== loopback + ':' + req.socket.localPort ||
        h.origin !== undefined || h.referer !== undefined || h['sec-fetch-site'] !== undefined) return send(403)
    if (h['transfer-encoding'] !== undefined) return send(400)
    try {
      if (req.method === 'GET' && req.url === prefix + 'services') {
        return send(200, await panelServiceSnapshot(supervisor))
      }
      if (req.method !== 'POST' || req.url !== prefix + 'action') return send(404)
      if (h['content-type'] !== 'application/json') return send(415)
      if (!h['content-length'] || Number(h['content-length']) > 256) return send(400)
      let body
      try {
        const chunks = []
        for await (const chunk of req) chunks.push(chunk)
        body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
      } catch { return send(400) }
      if (body?.target !== 'works' || body.op !== 'ensure' || Object.keys(body).length !== 2) return send(403)
      // Never forward arbitrary commands, plugin operations or persona reads.
      const { ok, service_check, status, healthy } = await supervisor.ensure('works')
      send(ok ? 200 : 409, { ok, service_check, status, healthy })
    } catch { send(503) }
  })
  server.maxConnections = 16
  server.on('error', error => onError(error.code))
  server.listen({ host: loopback, port, exclusive: true })
  server.unref()
  return server
}
