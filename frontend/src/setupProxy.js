// Development only (`npm start`): forward /api to the Django dev server so the
// app uses the same relative API URL and cookies as in production, where
// Django serves the SPA itself.
const { createProxyMiddleware } = require('http-proxy-middleware');

module.exports = function setupProxy(app) {
  app.use(
    '/api',
    createProxyMiddleware({
      target: process.env.API_PROXY_TARGET || 'http://localhost:8000',
      changeOrigin: false, // keep Host so Django's CSRF origin check passes
    }),
  );
};
