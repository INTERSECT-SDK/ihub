import assert from 'node:assert/strict'
import test from 'node:test'

import {
  buildJupyterContentsUrl,
  buildProjectContentsReadUrl,
  buildProjectContentsSaveUrl,
  buildProjectEditorRoute,
  buildProjectFileRoute,
  encodePathSegments,
  getProjectFileNameForDisplay,
  getJupyterUserFromServerUrl,
  getLogicalFilePath,
} from './project-file-path.ts'

test('encodes reserved characters, spaces, and Unicode segment-by-segment', () => {
  assert.equal(
    encodePathSegments('folder #1/query? 100%/文 件.json'),
    'folder%20%231/query%3F%20100%25/%E6%96%87%20%E4%BB%B6.json',
  )
})

test('builds the same canonical route from project and full-path inputs', () => {
  const expected =
    '/project/project-id/folder%20%231/query%3F%20100%25/%E6%96%87.json'

  assert.equal(
    buildProjectFileRoute('project-id', 'folder #1/query? 100%/文.json'),
    expected,
  )
  assert.equal(
    buildProjectEditorRoute('project-id/folder #1/query? 100%/文.json'),
    expected,
  )
})

test('reconstructs catch-all segments without decoding percent-like filenames', () => {
  const logicalPath = getLogicalFilePath([
    'nested%20folder',
    'literal%2523name.json',
  ])

  assert.equal(logicalPath, 'nested folder/literal%23name.json')
  assert.equal(
    buildJupyterContentsUrl(
      'http://localhost/ijupyterhub/user/example',
      `projects/project-id/${logicalPath}`,
    ),
    'http://localhost/ijupyterhub/user/example/api/contents/projects/project-id/nested%20folder/literal%2523name.json',
  )
})

test('preserves malformed route escapes and literal percent-like filenames', () => {
  assert.equal(getLogicalFilePath(['incomplete%2']), 'incomplete%2')
  assert.equal(
    getProjectFileNameForDisplay('literal%20name.json'),
    'literal%20name.json',
  )
})

test('renders names created by the legacy double-encoded launcher', () => {
  assert.equal(
    getProjectFileNameForDisplay('New%20Campaign%201.icmp'),
    'New Campaign 1.icmp',
  )
  assert.equal(
    getProjectFileNameForDisplay('New%20LLM%20Chat%202.ichat'),
    'New LLM Chat 2.ichat',
  )
})

test('reads project contents through the iHub API for the Jupyter user', () => {
  assert.equal(
    buildProjectContentsReadUrl(
      'projects/project-id/nested folder/literal%23name.json',
      'dev.user+test@example.com',
    ),
    '/api/v1/contents/read/projects/project-id/nested%20folder/literal%2523name.json' +
      '?jupyter_user=dev.user%2Btest%40example.com',
  )
})

test('saves project contents through the iHub API for the Jupyter user', () => {
  assert.equal(
    buildProjectContentsSaveUrl(
      'projects/project-id/nested folder/literal%23name.json',
      'dev.user+test@example.com',
    ),
    '/api/v1/contents/save/projects/project-id/nested%20folder/literal%2523name.json' +
      '?jupyter_user=dev.user%2Btest%40example.com',
  )
})

test('parses the Jupyter user from a JupyterHub user-server URL', () => {
  assert.equal(
    getJupyterUserFromServerUrl('/ijupyterhub/user/dev.user@example.com'),
    'dev.user@example.com',
  )
  assert.equal(
    getJupyterUserFromServerUrl(
      'http://localhost/ijupyterhub/user/dev.user%40example.com/',
    ),
    'dev.user@example.com',
  )
  assert.equal(getJupyterUserFromServerUrl('http://localhost:8888'), null)
})
