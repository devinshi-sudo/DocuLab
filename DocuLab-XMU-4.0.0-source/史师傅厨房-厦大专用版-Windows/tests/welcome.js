// Run with node tests/welcome.js. No browser or campus credentials needed.
const fs = require('fs'), assert = require('node:assert/strict');
const source = fs.readFileSync('web/app.js', 'utf8');
const html = fs.readFileSync('web/index.html', 'utf8');
const groups = () => ({options: [], append(o) { this.options.push(o); }});
const document = {createElement(type) { assert.equal(type, "optgroup"); return groups(); }};
const Option = function(label, value) {this.value = value; this.label = label;};
let fields, state, lastBody, fail;
const $ = id => {
  assert(html.includes('id="' + id.slice(1) + '"'), id);
  return fields[id] ??= {
    value: '', hidden: true, checked: id === '#campusSkip', disabled: false, focus(){},
    classList: {toggle(){}}, groups: [],
    append(group){this.groups.push(group); if (!this.value) this.value = group.options[0].value;},
    addEventListener(type, cb) {this[type+'Event'] = cb;},
    showModal(){this.open = true;},
    close(action){this.returnValue = action; this.open = false; this.closeEvent();}
  };
};
function reset() {
  fields = {}; fail = false; lastBody = null;
  state = JSON.parse(fs.readFileSync('core/presets.json','utf8'));
  state.settings.ocr_provider_id = 'minicpm';
  state.settings.ocr_model_id = 'MiniCPM-OCR-1.0';
}
async function api(url, options) {
  assert.equal(url, '/api/xmu/setup');
  lastBody = JSON.parse(options.body);
  if (fail) throw new Error('offline');
  state.settings.xmu_ocr_chosen = state.settings.xmu_translate_chosen = '1';
  if (lastBody.bind_key) state.providers.find(p=>p.id==='xmu').api_key = '••••••••';
  return {ok:true, tested:lastBody.test};
}
function loadSettings(){}
function loadProviders(){}
function toast(){}
const ask = eval('(() => {' + source.slice(source.indexOf('function isProviderReady'), source.indexOf('const modelPickerState')) +
  source.slice(source.indexOf('async function askForCampusKey'), source.indexOf('async function initApp')) +
  'return askForCampusKey;})()');
const submit = id => $('#campusBind').onsubmit({submitter:$(id), preventDefault(){}});
async function run() {
  reset();
  let done = ask();
  assert($('#campusWelcome').open);
  assert($('#campusOcr').groups[0].options[0].label.includes('MiniCPM'));
  assert.equal($('#campusModel').groups[0].label, '厦门大学 · 南强智枢');
  assert($('#campusModel').groups[0].options[0].label.includes('glm-5.3-flash-local'));
  assert(!$('#campusModel').groups.some(g=>g.label.includes('MiniCPM')));
  assert(!$('#campusOcr').groups.some(g=>g.label.includes('南强智枢')));
  await submit('#campusSave');
  await done;
  assert.equal(lastBody.ocr_provider_id,'minicpm');
  assert.equal(lastBody.translate_model_id,'glm-5.3-flash-local');
  assert(!('api_key' in lastBody));
  fields = {};
  await ask();
  assert(!$('#campusWelcome').open);

  reset();
  state.providers.find(p=>p.id==='xmu').api_key='••••••••';
  await ask();
  assert(!$('#campusWelcome').open);
  reset();
  done = ask();
  $('#campusStart').checked = true;
  $('#campusStart').onchange();
  assert(!$('#campusCredentials').hidden);
  $('#campusKey').value = 'dummy';
  $('#campusModel').value = '1';
  fail = true;
  await submit('#campusTest');
  assert($('#campusWelcome').open);
  assert.equal($('#campusStatus').textContent, 'offline');
  assert(!$('#campusSave').disabled);
  fail = false;
  await submit('#campusSave');
  await done;
  assert.equal(lastBody.translate_model_id, 'deepseek-v4.1-flash');
  assert.equal(lastBody.api_key, 'dummy');
  assert(!lastBody.test);
  assert.equal($('#campusKey').value, '');
  reset();
  done = ask();
  $('#campusOcr').value = $('#campusOcr').groups.find(g=>g.label.includes('MinerU')).options[0].value;
  $('#campusModel').value = $('#campusModel').groups.find(g=>g.label==='DeepSeek').options[0].value;
  await submit('#campusSave');
  await done;
  assert.equal(lastBody.translate_provider_id, 'deepseek');
  assert.equal(lastBody.ocr_provider_id, 'mineru');
  console.log('First-run model selection, repeat launch, binding and offline checks passed');
}
run().catch(e => {console.error(e);process.exitCode=1;});
