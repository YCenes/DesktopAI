import {it,expect} from 'vitest';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {taskGoal} from '../src/WindowsTaskHistory';
const css=readFileSync(resolve(process.cwd(),'src/style.css'),'utf8');
function token(name){return css.match(new RegExp(name+':(#[a-f0-9]{6})'))[1];}
function luminance(color){const v=[1,3,5].map(i=>parseInt(color.slice(i,i+2),16)/255).map(x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4);return .2126*v[0]+.7152*v[1]+.0722*v[2];}
function contrast(a,b){const x=luminance(a),y=luminance(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);}
it('normal text, muted text and primary actions meet AA text contrast',()=>{
 for(const background of ['--bg','--surface','--raised'])for(const foreground of ['--text','--muted'])expect(contrast(token(foreground),token(background))).toBeGreaterThanOrEqual(4.5);
 expect(contrast(token('--accent-ink'),token('--accent'))).toBeGreaterThanOrEqual(4.5);
});
it.each([['windows.notepad','Not Defteri'],['windows.explorer','Dosya Gezgini'],['windows.edge','Microsoft Edge'],['windows.vscode','Visual Studio Code']])('application task presentation uses its actual canonical target: %s',(app_id,name)=>{
 const task={action:{tool_id:'windows.open_app',arguments:{app_id}}};
 expect(taskGoal(task)).toBe(`${name} uygulamasını aç`);
});
