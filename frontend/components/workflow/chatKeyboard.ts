type SendKey={key:string;shiftKey:boolean;ctrlKey:boolean;altKey:boolean;metaKey:boolean;repeat:boolean;nativeEvent:{isComposing?:boolean;keyCode?:number};preventDefault:()=>void};
export function sendOnEnter(event:SendKey,blocked:boolean,send:()=>void){
 if(event.key!=='Enter'||event.shiftKey||event.ctrlKey||event.altKey||event.metaKey||event.nativeEvent.isComposing||event.nativeEvent.keyCode===229)return;
 event.preventDefault();
 if(!blocked&&!event.repeat)send();
}
