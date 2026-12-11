// Fixed SQL the index check reads, and what it must leave alone.
export async function queries(db, table, sql) {
  await db.prepare('-- first\n /* then */ SELECT 1 FROM a').all()
  await db.prepare(`SELECT 2
    FROM b`).all()
  await db.prepare('SELECT 3 ' + 'FROM c').bind(1).all()
  await db.exec('DELETE FROM d')
  await db.prepare(`SELECT * FROM ${table}`).all()
  await db.prepare(sql).all()
  ;/SELECT/.exec('SELECT * FROM regex')
  router.exec('selection of the day')
}
