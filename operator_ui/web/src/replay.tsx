/** Diagnostic replay of captured API snapshots; does not control the robot. */
import React from 'react';
import {readFileSync} from 'node:fs';
import {renderToString} from 'react-dom/server';
import {App,type Snapshot} from './App';
const path=process.argv[2];
if(!path)throw new Error('Provide a captured snapshots JSON file');
const snapshots=JSON.parse(readFileSync(path,'utf8')) as Snapshot[];
for(const snapshot of snapshots)renderToString(<App initialSnapshot={snapshot}/>);
console.log(`Rendered ${snapshots.length} actual task snapshots without errors`);
