import type {SystemDetails} from './systemTools';
const value=(v:number|null,unit='')=>v===null?'Kullanılamıyor':`${v.toLocaleString('tr-TR',{maximumFractionDigits:2})}${unit}`;
const gib=(v:number)=>value(v/2**30,' GiB');const yes=(v:boolean|null)=>v===null?'Bilinmiyor':v?'Evet':'Hayır';
export function SystemResult({details}:{details:SystemDetails}){
 const d=details.data;let rows:[string,string][]=[];
 switch(d.kind){
 case 'cpu':rows=[['Kullanım',value(d.utilization_percent,' %')],['Örnekleme',value(d.sample_ms,' ms')],['Mantıksal işlemci',value(d.logical_processors)],['Fiziksel çekirdek',value(d.physical_cores)],['Mimari',d.architecture],['Ölçüm kapsamı',d.coverage==='machine'?'Makine toplamı':'Desteklenmiyor']];break;
 case 'memory':rows=[['Toplam RAM',gib(d.total_bytes)],['Kullanılabilir RAM',gib(d.available_bytes)],['Kullanılan RAM',gib(d.used_bytes)],['Kullanım',value(d.utilization_percent,' %')]];break;
 case 'power':rows=[['Pil var',yes(d.battery_present)],['Prizde',yes(d.ac_online)],['Şarj oluyor',yes(d.charging)],['Pil',value(d.percent,' %')],['Tahmini kalan',value(d.remaining_seconds,' saniye')]];break;
 case 'disk':rows=[['Sürücü',`${d.drive}:`],['Kullanıcıya görünen kapasite',gib(d.caller_capacity_bytes)],['Kullanıcıya kullanılabilir',gib(d.available_to_user_bytes)],['Volume toplam boş alan',gib(d.volume_free_bytes)]];break;
 case 'system':rows=[['Windows çekirdek sürümü',`${d.os_major}.${d.os_minor} · build ${d.os_build}`],['Mimari',d.architecture],['Mantıksal işlemci',value(d.logical_processors)],['Fiziksel çekirdek',value(d.physical_cores)],['Toplam RAM',gib(d.physical_ram_bytes)]];break;
 case 'audio':case 'audio_mutation':rows=[['Çıkış','Varsayılan multimedia çıkışı'],['Sistem ses düzeyi',value(d.percent,' %')],['Sessiz',yes(d.muted)]];if(d.kind==='audio_mutation')rows.push(['Önceki düzey',value(d.before_percent,' %')],['Değişiklik doğrulandı',yes(d.write_verified)]);break;
 case 'apps':rows=d.apps.map(a=>['Gözlenen uygulama',a.observed_name]);break;
 }
 return <section className="system-result" aria-label="Yerel sistem sonucu">
  <p>Ölçüm: {new Date(details.observed_at_utc_ms).toLocaleString('tr-TR')} · {value(details.duration_ms,' ms')} · {({available:'Mevcut',partial:'Kısmi sonuç',unavailable:'Kullanılamıyor'})[details.availability]}</p>
  <dl>{rows.map(([name,text],i)=><div key={i}><dt>{name}</dt><dd>{text}</dd></div>)}</dl>
  {details.reason_code&&<p>Ölçüm durumu: {details.reason_code}</p>}
  {d.kind==='memory'&&<p>Kullanılabilir RAM boş RAM ile aynı değildir; commit ve process RSS ile toplanmaz.</p>}
  {d.kind==='apps'&&<p>Tam process envanteri değildir. Kimliği doğrulanmamış adlar; listeden işlem yürütülmez. Atlanan: {d.skipped_count} · {d.truncated?'Liste sınırlandırıldı.':'Örnek tamamlandı.'}</p>}
 </section>;
}
