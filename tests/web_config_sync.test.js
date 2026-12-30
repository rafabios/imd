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

const loginCheck = vm.runInNewContext('(' + source.slice(source.indexOf('function needsYoutubeLogin('), source.indexOf('function detectYoutubeBrowser(')) + ')');
test('YouTube login challenge in a direct download or a partially failed batch', () => {
  const logs = ['ERROR: [youtube] n47U-v3v1-Q: Sign in to confirm you’re not a bot.'];
  assert.ok(loginCheck({status:'failed', logs}));
  assert.ok(loginCheck({status:'succeeded', progress:{failed:1}, logs:[logs[0].replace('’', "'")]}));
  assert.ok(!loginCheck({status:'succeeded', logs}));
  assert.ok(!loginCheck({status:'canceled', logs}));
  assert.ok(!loginCheck({status:'failed', logs:['FileNotFoundError']}));
  assert.ok(!loginCheck(null));
});

test('suggests a supported desktop browser without treating Edge as Chrome', () => {
  const detect = vm.runInNewContext('(' + source.slice(source.indexOf('function detectYoutubeBrowser('), source.indexOf('// Only replay')) + ')');
  assert.equal(detect('Chrome/145 Edg/145'), 'edge');
  assert.equal(detect('Firefox/140'), 'firefox');
  assert.equal(detect('Chrome/145 Safari/537'), 'chrome');
  assert.equal(detect('Chrome/145 Electron/40'), '');
  assert.equal(detect('Safari/537'), '');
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

test('dedicated login is a fallback only after the normal session fails', () => {
  const offer = vm.runInNewContext('(' + source.slice(source.indexOf('function offerDedicatedSession('), source.indexOf('const connectButton =')) + ')', {needsYoutubeLogin: loginCheck});
  const task = {status:'failed', logs:['Sign in to confirm you’re not a bot']};
  assert.ok(!offer(task, null));
  assert.ok(!offer(task, 'off'));
  assert.ok(offer(task, 'chrome'));
  assert.ok(offer({...task, logs:['ERROR: Could not copy Chrome cookie database.']}, null));
  assert.ok(!offer({...task, status:'succeeded'}, 'chrome'));
  assert.ok(!offer({...task, logs:['FileNotFoundError']}, 'chrome'));
});

test('Chrome failure brings the connection button into view once across polls', () => {
  let scrolls = 0;
  const notice = {dataset:{}, querySelector:()=>({}), scrollIntoView:()=>scrolls++};
  const dedicated = {};
  const context = vm.createContext({
    loginNotice:notice, location:{hash:'#download'}, currentConfig:{ytdlp:{cookies_from_browser:'chrome'}},
    document:{querySelector:id=>id === '#youtube-dedicated' ? dedicated : {nextElementSibling:{}}},
    confirmButton:{}, browserChoice:{}, loginResult:{}, lastYoutubeRequest:null, needsYoutubeLogin:loginCheck
  });
  vm.runInContext(source.slice(source.indexOf('function refreshLoginNotice('), source.indexOf('const connectButton ='))
    + source.slice(source.indexOf('function renderDownloadTask(')).split('  const running =')[0] + '}', context);
  const task = {id:'wav', status:'running', logs:['ERROR: Could not copy Chrome cookie database.']};
  context.renderDownloadTask(task);
  assert.ok(notice.hidden);
  task.status = 'failed';
  context.renderDownloadTask(task);
  context.renderDownloadTask(task);
  assert.equal(dedicated.hidden, false);
  assert.equal(scrolls, 1);
});
