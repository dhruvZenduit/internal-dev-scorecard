// `req.user` is populated by the attachUser middleware on every request, so the
// whole app can read it without narrowing at each handler.
import type { AuthUser } from './types.js';

declare global {
  namespace Express {
    interface Request {
      user: AuthUser | null;
    }
  }
}
