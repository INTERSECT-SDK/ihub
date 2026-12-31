import assert from 'node:assert/strict'
import test from 'node:test'

import { isSyncConflictCopy } from './project-file-conflict.ts'

test('sync conflict copies are recognised by name', () => {
  for (const name of [
    'nb.conflict-dev.user.ipynb',
    'data.conflict-ana-2.csv',
    'README.conflict-ana',
  ]) {
    assert.equal(isSyncConflictCopy(name), true, name)
  }
})

test('ordinary files are not conflict copies', () => {
  for (const name of ['nb.ipynb', 'conflict-notes.txt', 'conflicts.md']) {
    assert.equal(isSyncConflictCopy(name), false, name)
  }
})
