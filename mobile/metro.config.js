const { getDefaultConfig } = require('expo/metro-config');
const http = require('node:http');

const config = getDefaultConfig(__dirname);
// Keep the web preview on one origin so browser and native use the same cookie API.
const enhance = config.server.enhanceMiddleware;
config.server.enhanceMiddleware = (middleware, server) => {
  const next = enhance ? enhance(middleware, server) : middleware;
  return (req, res, done) => {
    if (!req.url.startsWith('/api/v1/')) return next(req, res, done);
    if (!['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress)) {
      res.writeHead(403);
      return res.end();
    }
    const proxy = http.request({
      hostname: '127.0.0.1', port: 5000, path: req.url, method: req.method,
      headers: { ...req.headers, host: '127.0.0.1:5000' },
    }, response => {
      res.writeHead(response.statusCode, response.headers);
      response.pipe(res);
    });
    proxy.on('error', () => {
      res.writeHead(502, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: 'Flask sunucusuna ulaşılamadı.' }));
    });
    req.pipe(proxy);
  };
};
module.exports = config;
