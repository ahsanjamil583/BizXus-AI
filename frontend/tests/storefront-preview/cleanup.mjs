import { spawnSync } from "node:child_process";
import process from "node:process";

export default async function cleanup() {
  const database = process.env.BIZXUS_PREVIEW_TEST_DB;
  if (!/^bizxus_preview_test_[a-f0-9]{16}$/.test(database || "")) throw new Error("Refusing cleanup of an unknown database");
  const code = `import os; from pymongo import MongoClient; name=os.environ['BIZXUS_PREVIEW_TEST_DB']; assert name.startswith('bizxus_preview_test_') and name!='bizxus_ai'; c=MongoClient('mongodb://127.0.0.1:27017',serverSelectionTimeoutMS=3000); c.drop_database(name); c.close()`;
  const result = spawnSync("python", ["-c", code], { env: process.env, encoding: "utf8", windowsHide: true });
  if (result.status !== 0) throw new Error(`Disposable preview database cleanup failed: ${result.stderr}`);
}
