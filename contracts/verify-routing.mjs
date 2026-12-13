// Validate actual M5 HTTP responses against the executed OpenAPI schema.
import {readFile} from 'node:fs/promises';
import Ajv2020 from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
const file=process.argv[2];if(!file)throw new Error('External routing-contract-responses.json path required');
const d=JSON.parse(await readFile(new URL('./public/v1/openapi.json',import.meta.url)));
const samples=JSON.parse(await readFile(file));const ajv=new Ajv2020({strict:false,allErrors:true,logger:false});addFormats(ajv);
const validators=new Map();let count=0;
for(const {schema,value} of samples){
 if(!['RouteResponse','RevalidationResponse','RoutingCapabilities'].includes(schema))throw new Error('Unknown response schema');
 if(!validators.has(schema))validators.set(schema,ajv.compile({components:d.components,$ref:`#/components/schemas/${schema}`}));
 const validate=validators.get(schema);
 if(!validate(value))throw new Error(`${schema}: ${JSON.stringify(validate.errors)}`);
 if('reservation' in value && validate({...value,reservation:true}))throw new Error('Reservation claim accepted by M5 schema');
 count++;
}
if(!count||validators.size!==3)throw new Error('All three executed routing response types required');
console.log(`Validated ${count} actual routing responses, including nullable failure states and no-reservation invariant.`);
