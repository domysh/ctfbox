const API_URL = import.meta.env.DEV ? "http://localhost:4040/api" : "/api"

export type Session = {
    token: string,
    admin: boolean,
}

export type Team = {
    id: number,
    name: string,
    pins: {
        pin: string,
        profile: number
    }[],
}

export type UserTeam = {
    id: number,
    team_name: string,
    profile: number,
    token: string,
}

/** An error with a message that can be shown to the user as it is. */
export class ApiError extends Error {
    constructor(message: string, readonly status?: number) {
        super(message);
    }
}

const request = async (path: string, options?: RequestInit) => {
    const response = await fetch(API_URL + path, options).catch(() => {
        throw new ApiError('Network error. Please try again.');
    });
    if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new ApiError(body?.msg ?? `The server answered with an error (${response.status}).`, response.status);
    }
    return response;
}

const login = (admin: boolean, field: string) => async (value: string): Promise<Session> => {
    const response = await request(admin ? '/admin/login' : '/user/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ [field]: value }),
    });
    return { token: (await response.json()).access_token, admin };
}

export const adminLogin = login(true, 'token');
export const userLogin = login(false, 'pin');

const authorized = (path: string, token: string) =>
    request(path, { headers: { 'Authorization': `Bearer ${token}` } });

export const fetchTeams = async (token: string): Promise<Team[]> =>
    (await authorized('/admin/teams', token)).json();

export const fetchUserTeam = async (token: string): Promise<UserTeam> =>
    (await authorized('/user/team', token)).json();

export const downloadConfig = async (token: string, fileName: string) => {
    const response = await authorized('/user/download_config/', token);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = fileName;
    link.click();
    URL.revokeObjectURL(url);
}
