import {readFileSync,writeFileSync} from "node:fs";
import {join} from "node:path";
import {groth16} from "snarkjs";
import {buildPoseidon} from "circomlibjs";
import {WitnessCalculatorBuilder} from "circom_runtime";
const start=performance.now(), [root,out]=process.argv.slice(2);
const read=(name)=>JSON.parse(readFileSync(join(root,name)));
const folder="results/comprehensive_revision_20260906/multi/";
const {base,beneficiaries}=read(folder+"synthetic_private_enrollment.json");
const roots=read(folder+"roots.json"),{snapshot}=read(folder+"root_input.json");
const b=beneficiaries[0],s=b.statement;
const id=snapshot.admissions.find(a=>a.statement.commitment===s.commitment).id;
const cp=roots.admissionOrder.indexOf(id);
const ep=roots.entitlementBindings.find(e=>e.admission===id&&Number(e.index)===1).pathIndex;
const input={...base,secret:b.secret,secretBlinding:b.secretBlinding,
    groupCode:s.group,quota:s.quota,voucherIndex:"1",value:String(roots.entitlementOrder[ep].value),
    credentialRoot:roots.credential.root,entitlementRoot:roots.entitlement.root,
    credentialPathElements:roots.credential.paths[cp].elements,credentialPathIndices:roots.credential.paths[cp].indices,
    entitlementPathElements:roots.entitlement.paths[ep].elements,entitlementPathIndices:roots.entitlement.paths[ep].indices,
    fallbackMode:"0",fallbackWindow:"0",fallbackTag:"0"};
const p=await buildPoseidon();
input.nullifier=p.F.toObject(p([read("zk/domain_tags.json").tags.nullifier.value,input.secret,input.campaignId,input.epoch,input.riskCell,input.category,input.voucherIndex,input.value,s.deployment_context].map(BigInt))).toString();
const calculator=await WitnessCalculatorBuilder(readFileSync(join(root,"zk/build/aidmesh_voucher_js/aidmesh_voucher.wasm")));
const witness=await calculator.calculateWTNSBin(input);
const key=readFileSync(join(root,"zk/build/aidmesh_dev_final.zkey"));
const vk=read("zk/build/verification_key.json");
const setup=performance.now()-start;
const rows=[];
for(let i=0;i<=10;i++){
    const t=performance.now();
    const {proof,publicSignals}=await groth16.prove(key,witness,undefined,{singleThread:true});
    const mid=performance.now();
    if(!await groth16.verify(vk,publicSignals,proof))throw Error("verification failed");
    const end=performance.now();
    rows.push({i,generate_ms:mid-t,verify_ms:end-mid,proof_bytes:8*32,proof,publicSignals});
}
writeFileSync(out,JSON.stringify({setup,rows}),{flag:"wx"});
process.exit(0);
