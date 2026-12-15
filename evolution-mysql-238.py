"""Run from Evolution API 2.3.8 with the Node environment active."""
from pathlib import Path
import json
import re
import subprocess

def check(ok, reason):
    if not ok:
        raise SystemExit(reason)

def fix_sources():
    changes = {}
    schema = Path("prisma/mysql-schema.prisma")
    original = schema.read_text(encoding="utf8")
    result = original
    for model, line in [
        ("IsOnWhatsapp", "  lid        String?  @db.VarChar(100)"),
        ("Label", "  @@unique([labelId, instanceId])"),
    ]:
        start = result.index("model " + model + " {")
        end = result.index("\n}", start)
        if line not in result[start:end]:
            result = result[:end] + "\n" + line + result[end:]
    changes[schema] = result
    for name, expected in [
        ("integrations/channel/whatsapp/whatsapp.baileys.service.ts", 12),
        ("integrations/channel/meta/whatsapp.business.service.ts", 1),
        ("integrations/chatbot/chatwoot/services/chatwoot.service.ts", 5),
        ("services/channel.service.ts", 8),
    ]:
        path = Path("src/api") / name
        text = path.read_text(encoding="utf8")
        result, count = re.subn(r"path: \['(\w+)'\]", r"path: '$.\1'", text)
        check(count in (0, expected) and len(re.findall(r"path: '\$\.\w+'", result)) == expected,
              "Unexpected JSON filters in " + name)
        changes[path] = result
    for path, text in changes.items():
        if path.read_text(encoding="utf8") != text:
            path.write_bytes(text.encode("utf8"))
            print("Patched", path)

probe = r"""
require('dotenv').config();
const db = new URL(process.env.DATABASE_CONNECTION_URI);
if (process.env.DATABASE_PROVIDER !== 'mysql' || db.protocol !== 'mysql:' ||
    db.hostname !== '127.0.0.1' || db.pathname !== '/elwsamgr_evolution') process.exit(2);
const client = new (require('@prisma/client').PrismaClient)();
(async () => {
  const query = sql => client.$queryRawUnsafe(sql);
  const rows = await query('SELECT DATABASE() AS db');
  if (rows[0].db !== 'elwsamgr_evolution') throw Error('Unexpected database');
  await query('SELECT `remoteJid`, `jidOptions` FROM `IsOnWhatsapp` LIMIT 0');
  let missing = false;
  try {
    await query('SELECT `lid` FROM `IsOnWhatsapp` LIMIT 0');
  } catch (e) {
    if (e.code !== 'P2010' || String(e.meta?.code) !== '1054') throw e;
    missing = true;
  }
  const indexes = await query('SHOW INDEX FROM `Label`');
  if (!indexes.some(i => i.Key_name === 'PRIMARY')) throw Error('Cannot verify Label indexes');
  const unique = new Map();
  for (const i of indexes) {
    if (Number(i.Non_unique) !== 0) continue;
    if (!unique.has(i.Key_name)) unique.set(i.Key_name, []);
    unique.get(i.Key_name)[Number(i.Seq_in_index)-1] = i.Column_name;
  }
  const indexed = [...unique.values()].some(cols => cols.join(',') === 'labelId,instanceId');
  if (!indexed) {
    if (indexes.some(i => i.Key_name === 'Label_labelId_instanceId_key')) throw Error('Conflicting Label index');
    if ((await query("SELECT 1 FROM Label WHERE labelId IS NOT NULL GROUP BY labelId, instanceId HAVING COUNT(*)>1 LIMIT 1")).length)
      throw Error('Duplicate labels: no data changed');
  }
  console.log(JSON.stringify({missing, indexed}));
})().catch(e => {console.error(e.code || e.message.split('\n')[0], e.meta?.code || '');process.exitCode=1}).finally(()=>client.$disconnect());
"""

def migration(name, sql):
    folder = Path("prisma/mysql-migrations") / name
    target = folder / "migration.sql"
    folder.mkdir(exist_ok=True)
    if not target.exists():
        target.write_bytes(sql.encode())
    check(target.read_text() == sql, "Unexpected migration contents")
    print("Prepared", name)

if __name__ == "__main__":
    check(json.loads(Path("package.json").read_text())["version"] == "2.3.8", "Wrong version")
    check(subprocess.check_output(["git","rev-parse","HEAD"]).strip() == b"182c255ae351ff31043d7d6b872799b809338c42", "Unexpected revision")
    result = subprocess.run(["node", "-e", probe], stdout=subprocess.PIPE, universal_newlines=True)
    check(result.returncode == 0 and result.stdout.strip(), "Database check failed. No changes made.")
    status = json.loads(result.stdout.strip().splitlines()[-1])
    print("LID_MISSING" if status["missing"] else "LID_PRESENT")
    print("INDEX_PRESENT" if status["indexed"] else "INDEX_REQUIRED")
    fix_sources()
    if status["missing"]:
        migration("20261214000000_restore_lid_mysql",
                  "ALTER TABLE `IsOnWhatsapp` ADD COLUMN `lid` VARCHAR(100) NULL;\n")
    if not status["indexed"]:
        migration("20261215000000_label_unique_mysql",
                  "CREATE UNIQUE INDEX `Label_labelId_instanceId_key` ON `Label`(`labelId`, `instanceId`);\n")
    print("Source patch ready")
