// schema.sql is read at runtime relative to the compiled module, so the build
// has to place it beside the output. Node's fs rather than `cp`, because this
// runs on Windows during development and Linux in the container.
import { cp, mkdir } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.join(here, '..');

await mkdir(path.join(root, 'dist', 'db'), { recursive: true });
await cp(path.join(root, 'src', 'db', 'schema.sql'), path.join(root, 'dist', 'db', 'schema.sql'));
console.log('copied src/db/schema.sql -> dist/db/schema.sql');
