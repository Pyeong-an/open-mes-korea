// Optional Khronos conformance check on the four locally generated fixtures.
// Install gltf-validator and three in the parent of the fixture folder, outside the lab.
"use strict";
const path=require("node:path");
const fs=require("node:fs");
const directory=path.resolve(process.argv[2]);
const {pathToFileURL}=require("node:url");
const assert=require("node:assert/strict");
const find=name=>require.resolve(name,{paths:[directory,path.join(directory,"../reader")]});
const validator=require(find("gltf-validator"));

async function verify(){
  const {GLTFLoader}=await import(pathToFileURL(find("three/examples/jsm/loaders/GLTFLoader.js")));
  const loader=new GLTFLoader();
  const expected={vision:3,maintenance:3,studio:48,csv:2};
  const reports=[];
  for(const source of ["vision","maintenance","studio","csv"]){
    const raw=fs.readFileSync(path.join(directory,source+".glb"));
    const {issues,validatorVersion}=await validator.validateBytes(raw);
    const {numErrors,numWarnings,numInfos,numHints}=issues;
    const {scene}=await loader.parseAsync(Uint8Array.from(raw).buffer,"");
    const machines=[];
    let meshes=0;
    scene.updateMatrixWorld(true);
    scene.traverse(node=>{
      if(node.isMesh)meshes++;
      if(node.userData.lane)machines.push(node);
      assert(node.matrixWorld.elements.every(Number.isFinite));
    });
    assert(meshes>0);
    assert.equal(machines.length,expected[source]);
    assert.equal(machines.filter(m=>m.userData.selected).length,1);
    const meta=scene.children[0].userData;
    assert.equal(meta.source,source);
    if(source==="vision"){
      // 90 degree turn around the factory origin, spacing doubled in the UI.
      const p=machines[0].matrixWorld.elements;
      assert(Math.abs(p[12])<1e-6&&Math.abs(p[14]+9.1)<1e-6);
    }else if(source==="maintenance"){
      assert.equal(machines[1].userData.sampleTick,81);
      assert.equal(meta.mode,"history");
    }else if(source==="studio"){
      assert.equal(meta.links.length,13);
      assert.equal(new Set(machines.map(m=>m.matrixWorld.elements.slice(12,15).join())).size,48);
    }else assert.equal(meta.row,3);
    reports.push({source,bytes:raw.length,meshes,lanes:machines.length,validatorVersion,
      numErrors,numWarnings,numInfos,numHints});
    if(numErrors||numWarnings){
      process.exitCode=1;
      console.error(issues.messages);
    }
  }
  console.log(JSON.stringify(reports,null,2));
}
verify().catch(error=>{console.error(error);process.exitCode=1;});
