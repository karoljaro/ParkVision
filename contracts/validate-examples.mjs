import {readFile} from 'node:fs/promises';
import Ajv2020 from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
const d=JSON.parse(await readFile('design/openapi.json'));const ajv=new Ajv2020({strict:false,allErrors:true,logger:false});addFormats(ajv);let count=0;
for(const [name,schema] of Object.entries(d.components.schemas)) {if(schema.example===undefined)continue;const v=ajv.compile({components:d.components,$ref:`#/components/schemas/${name}`});if(!v(schema.example))throw new Error(`${name}: ${JSON.stringify(v.errors)}`);count++;}
console.log(`Validated ${count} design schema examples.`);

const envelope=JSON.parse(await readFile('engine-bridge/v1/publication.schema.json'));const check=ajv.compile(envelope);const sample=d.components.schemas.BridgePublication.example;if(!check(sample))throw new Error(JSON.stringify(check.errors));
for(const bad of [{...sample,bridge_version:99},{...sample,event_index:42},{...sample,installation_epoch:undefined}])if(check(bad))throw new Error('Unsupported bridge version/identity accepted');
const {createHash}=await import('node:crypto');if(createHash('sha256').update(Buffer.from(sample.snapshot_base64,'base64')).digest('hex')!==sample.snapshot_sha256)throw new Error('Bridge example hash mismatch');
console.log('Bridge schema and actual embedded Engine snapshot hash verified.');

// Source v2 is independent of bridge transport v1. Historical v1 examples stay frozen.
const source = JSON.parse(await readFile('engine-source/v2/publication.schema.json'));
const sourceCheck = ajv.compile(source);
const snapshot2 = JSON.parse(await readFile('engine-source/v2/fixtures/runtime.snapshot.json'));
const event2 = JSON.parse(await readFile('engine-source/v2/fixtures/runtime.event.json'));
function pair(snapshot, event) {
  return sourceCheck(snapshot) && sourceCheck(event) &&
    snapshot.run_id === snapshot.publication.run_id &&
    event.snapshot.run_id === event.snapshot.publication.run_id &&
    event.event_index === snapshot.publication.event_index &&
    JSON.stringify(event.snapshot) === JSON.stringify(snapshot);
}
if (!pair(snapshot2, event2)) throw new Error('Invalid v2 fixture pair');
for (const index of ['0', '9007199254740991', '9007199254740992', '9007199254740993', '18446744073709551615']) {
  const s = structuredClone(snapshot2); s.publication.event_index = index;
  const e = {...event2, event_index:index, snapshot:s};
  if (!pair(s,e) || BigInt(JSON.parse(JSON.stringify(s)).publication.event_index) !== BigInt(index)) throw new Error('Lost identity precision');
}
for (const index of [0, true, null, '', '-1', '+1', '01', '1.0', '1e3', '1\n', '18446744073709551616', '999999999999999999999', '١']) {
  const s = structuredClone(snapshot2); s.publication.event_index = index;
  if (sourceCheck(s)) throw new Error(`Invalid identity accepted: ${index}`);
}
for (const version of [1,3,true]) {
  if (sourceCheck({...snapshot2,schema_version:version})) throw new Error('Unknown source schema accepted');
}
if (pair(snapshot2,{...event2,event_index:'6'})) throw new Error('Conflicting journal index accepted');
const conflict = structuredClone(snapshot2); conflict.publication.run_id = '0'.repeat(32);
if (pair(conflict,{...event2,snapshot:conflict})) throw new Error('Conflicting run accepted');
console.log('Source v2 schemas, cross-field identity and uint64/BigInt boundaries verified.');
