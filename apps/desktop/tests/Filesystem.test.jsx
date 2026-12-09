import {describe,it,expect,vi} from 'vitest';
import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {decodeFs,fsDetails,fsArguments} from '../src/filesystem';
import {decodeTask} from '../src/tasks';
import {decodeRouting} from '../src/routing';
import {render,screen,fireEvent,waitFor} from '@testing-library/react';
const {invoke}=vi.hoisted(()=>({invoke:vi.fn()}));
vi.mock('@tauri-apps/api/core',()=>({invoke}));
import {FilesystemTask,FilesystemPermissions} from '../src/FilesystemPanel';
const root=resolve('../..');
const data=JSON.parse(execFileSync(resolve(root,'.venv/Scripts/python.exe'),[resolve(root,'apps/backend/tests/filesystem_fixture.py')],{cwd:root,encoding:'utf8',env:{...process.env,NOVA_LOAD_LOCAL_ENV:'0',AI_GATEWAY_API_KEY:''},maxBuffer:256*1024}));
describe('filesystem actual Python / TypeScript contracts',()=>{
 it('roundtrips all eight actual Windows authenticated API results',()=>{
  data.states.forEach(v=>decodeFs(v,'state'));data.previews.forEach(v=>decodeFs(v,'goal'));data.tasks.forEach(v=>decodeTask(v));data.routes.forEach(v=>decodeRouting(v));data.selections.forEach(v=>decodeFs(v,'select'));decodeFs(data.content,'content');decodeFs(data.staged,'content_stage');decodeFs(data.root_preview,'root_preview');
 });
 it('rejects extra arguments, mismatched results and authority fields',()=>{
  const a=data.tasks[0].action;expect(fsArguments(a.tool_id,{...a.arguments,overwrite:true})).toBe(false);
  expect(fsDetails({...data.tasks[0].result.details,permissions:['all']})).toBe(false);
  const bad=structuredClone(data.tasks[0]);bad.result.details.operation='windows.create_directory';expect(()=>decodeTask(bad)).toThrow();
  expect(()=>decodeFs({...data.states[0],credential:'forbidden'},'state')).toThrow();
 });
 it('never submits on mount or preview and requires separate mutation approval',async()=>{
  invoke.mockReset();invoke.mockImplementation(async(_cmd,{request})=>{
   if(request.operation==='state')return data.states[1];
   if(request.operation==='goal')return data.previews[4];
   throw new Error('Unexpected operation');
  });
  render(<FilesystemTask connected goal="Seçili klasörde Hedef adında bir klasör oluştur."/>);
  await waitFor(()=>expect(invoke).toHaveBeenCalledTimes(1));
  expect(invoke.mock.calls.every(c=>c[1].request.operation==='state')).toBe(true);
  fireEvent.click(screen.getByRole('button',{name:'İsteği önizle'}));
  await screen.findByRole('button',{name:'Açıkça gönder'});
  expect(invoke.mock.calls.map(c=>c[1].request.operation)).toEqual(['state','goal']);
  expect(screen.queryByRole('button',{name:'Bu dosya değişikliğini onayla'})).toBeNull();
 });
 it('root preview never admits or grants permissions automatically',async()=>{
  invoke.mockReset();invoke.mockImplementation(async(_cmd,{request})=>request.operation==='state'?data.states[0]:data.root_preview);
  render(<FilesystemPermissions connected/>);await waitFor(()=>expect(invoke).toHaveBeenCalled());
  fireEvent.change(screen.getByLabelText('İzin verilecek mevcut klasör yolu'),{target:{value:'C:/Synthetic'}});
  fireEvent.click(screen.getByRole('button',{name:'Kökü incele'}));
  await screen.findByRole('button',{name:'Bu kökü açıkça kabul et'});
  expect(invoke.mock.calls.every(c=>['state','root_preview'].includes(c[1].request.operation))).toBe(true);
 });
});
