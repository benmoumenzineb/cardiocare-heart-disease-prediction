import { spawn } from 'node:child_process';
import net from 'node:net';
import { setTimeout as delay } from 'node:timers/promises';

const root = process.cwd();
const python = process.env.PYTHON_EXECUTABLE || 'python';
const children = [];
let stopping = false;

function stopChildren() {
  if (stopping) return;
  stopping = true;
  for (const child of children) if (child.exitCode === null) child.kill('SIGTERM');
}
process.on('SIGINT', () => { stopChildren(); process.exit(130); });
process.on('SIGTERM', () => { stopChildren(); process.exit(143); });

function launch(command, args, name) {
  const child = spawn(command, args, { cwd: root, stdio: 'inherit' });
  children.push(child);
  child.on('error', error => console.error(`[${name}] Impossible de démarrer : ${error.message}`));
  return child;
}

function portIsFree(port) {
  return new Promise(resolve => {
    const server = net.createServer();
    server.once('error', () => resolve(false));
    server.once('listening', () => server.close(() => resolve(true)));
    server.listen(port, '127.0.0.1');
  });
}

async function isCurrentApiReady(port) {
  try {
    const response = await fetch(`http://127.0.0.1:${port}/api/health`, { signal: AbortSignal.timeout(700) });
    if (!response.ok) return false;
    const health = await response.json();
    return health.api_version === '0.3.0' && health.model_loaded === true && health.database_ready === true && health.auth_enabled === true;
  } catch { return false; }
}

let apiPort = null;
let api = null;
for (let port = 8000; port <= 8010; port += 1) {
  if (await isCurrentApiReady(port)) { apiPort = port; break; }
  if (await portIsFree(port)) {
    apiPort = port;
    api = launch(python, ['-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', String(port), '--no-access-log'], 'API');
    for (let attempt = 0; attempt < 60; attempt += 1) {
      if (api.exitCode !== null) break;
      if (await isCurrentApiReady(port)) break;
      await delay(500);
    }
    if (await isCurrentApiReady(port)) break;
    apiPort = null;
    stopChildren();
    break;
  }
}

if (apiPort === null) {
  console.error('\nCardioCare n’a pas démarré : impossible de lancer l’API et de charger le pipeline sur les ports 8000 à 8010. Vérifiez les dépendances Python et le fichier modèle.');
  stopChildren();
  process.exit(1);
}

process.env.CARDIOCARE_API_TARGET = `http://127.0.0.1:${apiPort}`;
console.log(`\nAPI, base SQLite et modèle prêts sur le port ${apiPort}. Interface : http://localhost:5174\n`);
const web = launch(process.execPath, ['node_modules/vite/bin/vite.js', '--host', 'localhost', '--port', '5174', '--strictPort'], 'Vite');
web.on('exit', code => {
  if (!stopping) { stopChildren(); process.exit(code ?? 1); }
});
api?.on('exit', code => {
  if (!stopping) {
    console.error(`\nL’API s’est arrêtée (code ${code ?? 'inconnu'}).`);
    stopChildren();
    process.exit(code ?? 1);
  }
});
