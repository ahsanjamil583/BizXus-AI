import { spawnSync } from "node:child_process";
import process from "node:process";

export default async function cleanup() {
  const database = process.env.BIZXUS_PREVIEW_TEST_DB;
  if (!/^bizxus_preview_test_[a-f0-9]{16}$/.test(database || "")) throw new Error("Refusing cleanup of an unknown database");
  const code = `import os; from urllib.parse import urlsplit; from pymongo import MongoClient; uri=os.environ.get('BIZXUS_TEST_MONGODB_URI','mongodb://127.0.0.1:27017'); parsed=urlsplit(uri); assert parsed.scheme=='mongodb' and parsed.hostname in {'127.0.0.1','localhost'}; name=os.environ['BIZXUS_PREVIEW_TEST_DB']; assert name.startswith('bizxus_preview_test_') and name!='bizxus_ai'; c=MongoClient(uri,serverSelectionTimeoutMS=3000); c.drop_database(name); c.close()`;
  const result = spawnSync("python", ["-c", code], { env: process.env, encoding: "utf8", windowsHide: true });
  if (result.status !== 0) throw new Error(`Disposable preview database cleanup failed: ${result.stderr}`);
}
