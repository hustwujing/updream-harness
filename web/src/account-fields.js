export const usernameHint='3–64 个字符，以英文字母或数字开头，可使用点、下划线和短横线。';
export const passwordHint='密码需为 8–256 个字符。';

export function usernameError(value){
 // NFKC plus the non-ASCII case folds that can yield an ASCII username.
 const name=value.normalize('NFKC').trim().replace(/[ßẞ]/g,'ss');
 if(name.includes('@'))return '不支持邮箱地址，请填写用户名。';
 if([...value].length>64||!/^[a-zA-Z0-9][a-zA-Z0-9_.-]{2,63}$/.test(name))return usernameHint;
 return '';
}

export function passwordError(value,{existing=false}={}){
 const length=[...value].length;
 if(existing)return !length?'请输入密码。':length>256?'密码不能超过 256 个字符。':'';
 if(!length)return '请输入密码。';
 if(length<8)return '密码太短，请至少输入 8 个字符。';
 return length>256?'密码太长，请控制在 256 个字符以内。':'';
}

export function repeatError(password,repeat){
 if(!repeat)return '请再次输入密码。';
 return password===repeat?'':'两次输入的密码不一致。';
}
