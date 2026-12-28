import { render, screen, userEvent } from '@testing-library/react-native';

import type { Presets } from '../src/api';
import { SignIn } from '../src/SignIn';

const presets: Presets = {
  operator: { email: 'operator@example.test', password: 'first' },
  approver: { email: 'approver@example.test', password: 'second' },
  admin: { email: 'admin@example.test', password: 'third' },
};

function button(name: string) {
  return screen.getByRole('button', { name });
}

test('starts empty, replaces both fields on role changes and submits only on request', async () => {
  const user = userEvent.setup();
  const onSubmit = jest.fn();
  await render(<SignIn presets={presets} onSubmit={onSubmit} busy={false} error={null} />);

  const email = screen.getByLabelText('Email');
  const password = screen.getByLabelText('Password');
  expect(email).toHaveDisplayValue('');
  expect(password).toHaveDisplayValue('');
  expect(button('Sign in')).toBeDisabled();

  await user.press(button('Operator'));
  expect(email).toHaveDisplayValue(presets.operator.email);
  expect(password).toHaveDisplayValue(presets.operator.password);
  await user.press(button('Approver'));
  expect(email).toHaveDisplayValue(presets.approver.email);
  expect(password).toHaveDisplayValue(presets.approver.password);
  expect(onSubmit).not.toHaveBeenCalled();

  await user.clear(email);
  expect(button('Sign in')).toBeDisabled();
  await user.type(email, 'new@example.test');
  await user.type(password, '!');
  await user.press(button('Sign in'));
  expect(onSubmit).toHaveBeenCalledTimes(1);
  expect(onSubmit).toHaveBeenCalledWith({
    role: 'approver',
    email: 'new@example.test',
    password: 'second!',
  });
});

test('reveals the password only when requested and masks the next preset', async () => {
  const user = userEvent.setup();
  await render(<SignIn presets={presets} onSubmit={jest.fn()} busy={false} error={null} />);

  await user.press(button('Admin'));
  const password = screen.getByLabelText('Password');
  expect(password).toHaveProp('secureTextEntry', true);
  await user.press(button('Show password'));
  expect(password).toHaveProp('secureTextEntry', false);
  expect(password).toHaveDisplayValue(presets.admin.password);
  await user.press(button('Hide password'));
  expect(password).toHaveProp('secureTextEntry', true);
  await user.press(button('Show password'));
  await user.press(button('Operator'));
  expect(password).toHaveProp('secureTextEntry', true);
});

test('blocks resubmission while busy and clears a failed login on edit, even after retry', async () => {
  const user = userEvent.setup();
  const props = { presets, onSubmit: jest.fn(), busy: false, error: null };
  const error = 'Invalid email or password.';
  await render(<SignIn {...props} />);
  await user.press(button('Admin'));
  await user.press(button('Sign in'));
  await screen.rerender(<SignIn {...props} busy />);
  expect(button('Signing in…')).toBeDisabled();
  expect(button('Operator')).toBeDisabled();

  await screen.rerender(<SignIn {...props} error={error} />);
  expect(screen.getByRole('alert')).toHaveTextContent(error);
  await user.type(screen.getByLabelText('Password'), '!');
  expect(screen.queryByRole('alert')).toBeNull();
  await user.press(button('Sign in'));
  await screen.rerender(<SignIn {...props} busy />);
  await screen.rerender(<SignIn {...props} error={error} />);
  expect(screen.getByRole('alert')).toHaveTextContent(error);
  await user.press(button('Operator'));
  expect(screen.queryByRole('alert')).toBeNull();
});
