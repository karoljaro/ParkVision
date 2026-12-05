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
