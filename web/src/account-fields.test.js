import {expect,it} from 'vitest';
import {passwordError,repeatError,usernameError,usernameHint} from './account-fields';

it('shows the username rule and distinguishes email addresses',()=>{
 for(const name of ['abc','123','ＡbＣ',' USER_name.1-2 ','Straße','a'.repeat(64)])expect(usernameError(name)).toBe('');
 for(const name of ['ab','-abc','a b','a'.repeat(65)])expect(usernameError(name)).toBe(usernameHint);
 expect(usernameError('test＠example.invalid')).toContain('不支持邮箱');
});

it('counts password code points without trimming or applying creation rules to login',()=>{
 for(const value of ['12345678',' '.repeat(8),'😃'.repeat(256)])expect(passwordError(value)).toBe('');
 expect(passwordError('')).toContain('请输入');
 for(const value of ['1234567','😃'.repeat(7)])expect(passwordError(value)).toContain('太短');
 expect(passwordError('a'.repeat(257))).toContain('太长');
 expect(passwordError('a',{existing:true})).toBe('');
 expect(passwordError('a'.repeat(257),{existing:true})).toContain('256');
 expect(repeatError('abcdefgh','')).toContain('再次');
 expect(repeatError('abcdefgh','abcdefgh ')).toContain('不一致');
 expect(repeatError('abcdefgh','abcdefgh')).toBe('');
});
