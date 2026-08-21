import express from 'express';
import type { Express, NextFunction, Request, Response } from 'express';
import helmet from 'helmet';
import cookieParser from 'cookie-parser';
import rateLimit from 'express-rate-limit';
import path from 'node:path';
import fs from 'node:fs';
import { config } from './config.js';
import { db } from './services/db.js';
import { attachUser, purgeExpired } from './middleware/auth.js';
import { authRouter } from './routes/auth.js';
import { uploadRouter } from './routes/upload.js';
import { dataRouter } from './routes/developers.js';

export function createApp(): Express {
  const app = express();
  app.disable('x-powered-by');
  app.set('trust proxy', 1); // behind the Cloudflare Tunnel while prototyping

  app.use(
    helmet({
      // The dashboard is same-origin and self-contained; no external assets.
      contentSecurityPolicy: {
        useDefaults: true,
        directives: {
          'default-src': ["'self'"],
          'script-src': ["'self'"],
          'style-src': ["'self'", "'unsafe-inline'"],
          'img-src': ["'self'", 'data:'],
          'connect-src': ["'self'"],
          'frame-ancestors': ["'none'"],
        },
      },
      crossOriginEmbedderPolicy: false,
    })
  );

  // Transcripts are the payload, so the body limit is generous but bounded.
  app.use(express.json({ limit: '64mb' }));
  app.use(cookieParser());
  app.use(attachUser);

  app.get('/api/health', (_req, res) => {
    res.json({
      ok: true,
      scoring_configured: Boolean(config.anthropicApiKey),
      collector_configured: Boolean(config.collectorToken),
      auth_enabled: config.authEnabled,
      model: config.model,
    });
  });

  app.use(
    '/api/auth',
    rateLimit({ windowMs: 60_000, max: 20, standardHeaders: true, legacyHeaders: false }),
    authRouter
  );
  app.use(
    '/api',
    rateLimit({ windowMs: 60_000, max: 30, standardHeaders: true, legacyHeaders: false }),
    uploadRouter
  );
  app.use('/api', dataRouter);

  if (config.serveStatic && fs.existsSync(config.staticDir)) {
    app.use(express.static(config.staticDir, { index: false }));
    app.get(/^\/(?!api\/).*/, (_req, res) => {
      res.sendFile(path.join(config.staticDir, 'index.html'));
    });
  }

  app.use((_req, res) => {
    res.status(404).json({ error: 'Not found.' });
  });

  app.use((err: unknown, _req: Request, res: Response, _next: NextFunction) => {
    console.error('[error]', err);
    const e = err as { status?: number; code?: string; message?: string };
    const status = e.status ?? (e.code === 'NO_API_KEY' ? 503 : 500);
    res.status(status).json({ error: e.message ?? 'Internal error.' });
  });

  return app;
}

if (process.env.NODE_ENV !== 'test') {
  const app = createApp();
  purgeExpired();
  const purgeTimer = setInterval(purgeExpired, 15 * 60 * 1000);
  purgeTimer.unref();

  const server = app.listen(config.port, () => {
    console.log(`DevScope backend on http://localhost:${config.port}`);
    console.log(`  database        ${config.dbFile}`);
    console.log(`  scoring model   ${config.model} (effort ${config.effort})`);
    if (!config.anthropicApiKey) console.log('  WARNING: ANTHROPIC_API_KEY unset — uploads will fail to score.');
    if (!config.collectorToken) console.log('  WARNING: COLLECTOR_TOKEN unset — uploads are refused.');
    if (!config.authEnabled) console.log('  WARNING: AUTH_ENABLED=false — dashboard is unauthenticated.');
  });

  // A busy port is an ordinary operator situation, not a crash: say what is
  // wrong and how to fix it instead of emitting an unhandled 'error' event.
  server.on('error', (err: NodeJS.ErrnoException) => {
    if (err.code === 'EADDRINUSE') {
      console.error(`\nPort ${config.port} is already in use, so the backend did not start.`);
      console.error('Something else — most often an earlier DevScope run — is still holding it.\n');
      console.error('Find and stop it:');
      console.error(`  Windows   netstat -ano | findstr :${config.port}     then  taskkill /F /PID <pid>`);
      console.error(`  macOS     lsof -nP -iTCP:${config.port} -sTCP:LISTEN   then  kill <pid>`);
      console.error(`\nOr run on a different port:  PORT=${config.port + 1} npm run dev\n`);
    } else if (err.code === 'EACCES') {
      console.error(`\nNot permitted to bind port ${config.port}. Ports below 1024 need elevation — pick a higher PORT.\n`);
    } else {
      console.error(`\nThe backend could not start: ${err.message}\n`);
    }
    process.exit(1);
  });

  // Clean shutdown so the SQLite file is closed properly on Ctrl-C and on
  // `docker stop` — an interrupted write is how a WAL database gets ugly.
  let shuttingDown = false;
  const shutdown = (signal: string): void => {
    if (shuttingDown) return;
    shuttingDown = true;
    console.log(`\n${signal} received — shutting down.`);
    clearInterval(purgeTimer);
    server.close(() => {
      try {
        db.close();
      } catch {
        /* already closed */
      }
      process.exit(0);
    });
    // Do not hang forever on a lingering keep-alive connection.
    setTimeout(() => process.exit(0), 5000).unref();
  };
  process.on('SIGINT', () => shutdown('SIGINT'));
  process.on('SIGTERM', () => shutdown('SIGTERM'));
}
