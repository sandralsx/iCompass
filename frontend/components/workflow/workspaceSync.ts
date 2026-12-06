type SignalChannel=Pick<BroadcastChannel,'onmessage'|'postMessage'|'close'>;
type SignalFactory=(name:string)=>SignalChannel;
export function workspaceSync(scope:string,refresh:()=>void,create:SignalFactory){
 const channel=create('icompass:workspace:'+scope);
 channel.onmessage=event=>{if(event.data==='changed')refresh();};
 return {notify:()=>channel.postMessage('changed'),close:()=>{channel.onmessage=null;channel.close();}};
}
