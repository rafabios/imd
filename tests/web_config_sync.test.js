const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8');
const sync = source.slice(source.indexOf('function syncDownloadDestinations('), source.indexOf('function renderConfigEditor('));
function run(previous, next, audio, soundcloud) {
  const fields = {'#audio-destination': {value: audio}, '#soundcloud-destination': {value: soundcloud}};
  let previews = 0;
  const context = {currentConfig: {paths: {music_dir: previous}}, document: {querySelector: key => fields[key]}, updateAudioDestinationPreview: () => previews++};
  vm.createContext(context);
  vm.runInContext(sync, context);
  context.syncDownloadDestinations({paths: {music_dir: next}});
  assert.equal(previews, 1);
  return Object.values(fields).map(field => field.value);
}
test('changed saved folder updates both populated download screens', () => {
  assert.deepEqual(run('old', 'new', 'old', 'old'), ['new', 'new']);
});
test('unrelated config saves preserve custom download destinations', () => {
  assert.deepEqual(run('default', 'default', 'Samples', 'Tracks'), ['Samples', 'Tracks']);
});
test('empty fields pick up configured folder', () => {
  assert.deepEqual(run('default', 'default', '', ''), ['default', 'default']);
});
test('both save and reload apply the shared config renderer', () => {
  for (const name of ['loadConfig', 'saveConfig']) {
    const body = source.split(`async function ${name}()`)[1].split('\nasync function ')[0];
    assert.match(body, /renderConfigEditor\(data.config\)/);
  }
  assert.match(source, /function renderConfigEditor\(config\)\s*\{\s*syncDownloadDestinations\(config\);\s*currentConfig = config;/);
});

const loginCheck = vm.runInNewContext('(' + source.slice(source.indexOf('function needsYoutubeLogin('), source.indexOf('// Only replay')) + ')');
test('YouTube login challenge in a direct download or a partially failed batch', () => {
  const logs = ['ERROR: [youtube] n47U-v3v1-Q: Sign in to confirm you’re not a bot.'];
  assert.ok(loginCheck({status:'failed', logs}));
  assert.ok(loginCheck({status:'succeeded', progress:{failed:1}, logs:[logs[0].replace('’', "'")]}));
  assert.ok(!loginCheck({status:'succeeded', logs}));
  assert.ok(!loginCheck({status:'canceled', logs}));
  assert.ok(!loginCheck({status:'failed', logs:['FileNotFoundError']}));
  assert.ok(!loginCheck(null));
});

test('retries the same link and options and tracks the new task', async () => {
  const calls = [];
  const context = vm.createContext({fetch: async (url, options) => {
    calls.push([url, options.body]);
    return {ok:true, clone: () => ({json: async () => ({ok:true, task:{id:calls.length}})})};
  }});
  vm.runInContext(source.slice(source.indexOf('let lastYoutubeRequest;'), source.indexOf('const loginNotice =')), context);
  await context.submitYoutubeRequest('/api/download/start', {body:'original link and destination'});
  await vm.runInContext('submitYoutubeRequest(lastYoutubeRequest.endpoint, lastYoutubeRequest.options)', context);
  assert.deepEqual(calls[0], calls[1]);
  assert.equal(vm.runInContext('lastYoutubeRequest.id', context), 2);
});

test('only the final attempt can request a login', () => {
  const logs = ['Sign in to confirm you’re not a bot', '[IMD_YT_RETRY]', 'Requested format is not available'];
  assert.ok(!loginCheck({status:'failed', logs}));
  assert.ok(loginCheck({status:'failed', logs:[...logs, 'IMD_YT_LOGIN']}));
  assert.ok(loginCheck({status:'failed', logs:['Could not copy Chrome cookie database']}));
});

test('only retry the current failed task in this tab', () => {
  const context = vm.createContext({lastYoutubeRequest:{id:'one'}, activeDownloadTaskId:'one', downloadRunning:false});
  vm.runInContext(source.slice(source.indexOf('function pendingYoutubeRetry'), source.indexOf('async function connectYoutube')), context);
  assert.ok(context.pendingYoutubeRetry('one'));
  assert.ok(!context.pendingYoutubeRetry('two'));
  context.downloadRunning = true;
  assert.ok(!context.pendingYoutubeRetry('one'));
  context.downloadRunning = false;
  context.activeDownloadTaskId = 'two';
  assert.ok(!context.pendingYoutubeRetry('one'));
});
