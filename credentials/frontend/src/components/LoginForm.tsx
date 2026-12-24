import { Button, Group, PasswordInput, PinInput } from '@mantine/core';
import { ReactNode, useState } from 'react';
import { adminLogin, ApiError, Session, userLogin } from '../scripts/net';
import { useSession } from '../scripts/utils';
import { Panel } from './Panel';

const PIN_LENGTH = 6;

type LoginFormProps = {
    title: string,
    login: (secret: string) => Promise<Session>,
    minLength: number,
    input: (value: string, onChange: (value: string) => void) => ReactNode,
}

const LoginForm = ({ title, login, minLength, input }: LoginFormProps) => {
    const [, setSession] = useSession();
    const [value, setValue] = useState('');
    const [error, setError] = useState('');
    const [loading, setLoading] = useState(false);

    return <Panel title={title} error={error}>
        <form onSubmit={(event) => {
            event.preventDefault();
            setLoading(true);
            setError('');
            login(value)
                .then(setSession)
                .catch((err: ApiError) => {
                    setError(err.message);
                    setLoading(false);
                });
        }}>
            {input(value, setValue)}
            <Group justify="flex-end" mt="xl">
                <Button type="submit" loading={loading} disabled={value.length < minLength}>Login</Button>
            </Group>
        </form>
    </Panel>
}

export const UserLogin = () => <LoginForm
    title="Insert your pin:"
    login={userLogin}
    minLength={PIN_LENGTH}
    input={(value, onChange) =>
        <PinInput size="md" length={PIN_LENGTH} type="number" mask value={value} onChange={onChange} />}
/>

export const AdminLogin = () => <LoginForm
    title="Admin Login"
    login={adminLogin}
    minLength={1}
    input={(value, onChange) =>
        <PasswordInput label="Token:" value={value} onChange={(event) => onChange(event.currentTarget.value)} />}
/>
