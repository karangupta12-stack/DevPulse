import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import axios from 'axios';
import { Command, AlertCircle, ArrowRight, Lock, Mail, User as UserIcon } from 'lucide-react';
import { useAuth } from '../context/AuthContext';

const registerSchema = z
  .object({
    name: z
      .string()
      .trim()
      .min(1, 'Name is required')
      .max(150, 'Name must be at most 150 characters'),
    email: z
      .string()
      .trim()
      .min(1, 'Email is required')
      .email('Please enter a valid email address'),
    password: z
      .string()
      .min(8, 'Password must be at least 8 characters long'),
    confirmPassword: z
      .string()
      .min(1, 'Please confirm your password'),
  })
  .refine((data) => data.password === data.confirmPassword, {
    message: 'Passwords do not match',
    path: ['confirmPassword'],
  });

type RegisterFormValues = z.infer<typeof registerSchema>;

export const Register: React.FC = () => {
  const { register: registerUser } = useAuth();
  const navigate = useNavigate();
  const [apiError, setApiError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<RegisterFormValues>({
    resolver: zodResolver(registerSchema),
    defaultValues: {
      name: '',
      email: '',
      password: '',
      confirmPassword: '',
    },
  });

  const onSubmit = async (values: RegisterFormValues) => {
    setApiError(null);
    try {
      await registerUser({
        name: values.name,
        email: values.email,
        password: values.password,
      });
      navigate('/dashboard', { replace: true });
    } catch (err: unknown) {
      if (axios.isAxiosError(err)) {
        if (err.response?.status === 429) {
          const seconds = Number(err.response.headers?.['retry-after']);
          setApiError(Number.isInteger(seconds) && seconds > 0
            ? `Too many attempts. Please wait ${seconds} ${seconds === 1 ? 'second' : 'seconds'} and try again.`
            : 'Too many attempts. Please wait a minute and try again.');
          return;
        }
        const data = err.response?.data;
        let fieldErrorHandled = false;

        if (data && typeof data === 'object') {
          if (Array.isArray(data.email) && data.email.length > 0) {
            setError('email', { message: 'Unable to use the provided email address.' });
            fieldErrorHandled = true;
          }
          if (Array.isArray(data.password) && data.password.length > 0) {
            setError('password', { message: String(data.password[0]) });
            fieldErrorHandled = true;
          }
          if (Array.isArray(data.name) && data.name.length > 0) {
            setError('name', { message: String(data.name[0]) });
            fieldErrorHandled = true;
          }
          if (Array.isArray(data.non_field_errors) && data.non_field_errors.length > 0) {
            setApiError('Unable to create account with the provided details.');
            fieldErrorHandled = true;
          } else if (typeof data.detail === 'string') {
            setApiError('Unable to create account with the provided details.');
            fieldErrorHandled = true;
          }
        }

        if (!fieldErrorHandled) {
          if (err.response?.status === 400) {
            setApiError('Unable to create account with the provided details.');
          } else {
            setApiError('An unexpected server error occurred. Please try again.');
          }
        }
      } else {
        setApiError('Unable to connect to the authentication service.');
      }
    }
  };

  return (
    <div className="min-h-screen w-full flex flex-col justify-center items-center px-4 py-12 bg-[#090d16] text-slate-100">
      {/* Brand Header */}
      <div className="flex items-center gap-2.5 mb-8">
        <div className="w-10 h-10 rounded-xl bg-indigo-600/20 border border-indigo-500/40 flex items-center justify-center text-indigo-400 shadow-lg shadow-indigo-500/10">
          <Command className="w-5 h-5" />
        </div>
        <span className="text-xl font-bold tracking-tight text-white">DevPulse</span>
      </div>

      {/* Card Container */}
      <div className="w-full max-w-md bg-[#111625] border border-slate-800/80 rounded-2xl p-8 shadow-2xl shadow-black/60">
        <div className="mb-6 text-center">
          <h1 className="text-2xl font-semibold tracking-tight text-white">Create an account</h1>
          <p className="text-sm text-slate-400 mt-1.5">Start building and collaborating with DevPulse</p>
        </div>

        {apiError && (
          <div
            role="alert"
            className="mb-6 p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/20 flex items-start gap-3 text-rose-400 text-sm"
          >
            <AlertCircle className="w-4 h-4 mt-0.5 shrink-0" />
            <span className="leading-snug">{apiError}</span>
          </div>
        )}

        <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-4">
          {/* Name Field */}
          <div>
            <label htmlFor="name" className="block text-xs font-medium text-slate-300 mb-1.5 uppercase tracking-wider">
              Full Name
            </label>
            <div className="relative">
              <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-500">
                <UserIcon className="w-4 h-4" />
              </div>
              <input
                id="name"
                type="text"
                autoComplete="name"
                disabled={isSubmitting}
                {...register('name')}
                placeholder="Ada Lovelace"
                className={`w-full bg-[#0c101c] text-white placeholder-slate-500 text-sm rounded-xl pl-10 pr-3.5 py-2.5 border transition-all focus:outline-none ${
                  errors.name
                    ? 'border-rose-500/60 focus:border-rose-500 focus:ring-1 focus:ring-rose-500'
                    : 'border-slate-800 focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500'
                } disabled:opacity-50 disabled:cursor-not-allowed`}
              />
            </div>
            {errors.name && (
              <p className="text-xs text-rose-400 mt-1.5 flex items-center gap-1">
                <span>{errors.name.message}</span>
              </p>
            )}
          </div>

          {/* Email Field */}
          <div>
            <label htmlFor="email" className="block text-xs font-medium text-slate-300 mb-1.5 uppercase tracking-wider">
              Email Address
            </label>
            <div className="relative">
              <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-500">
                <Mail className="w-4 h-4" />
              </div>
              <input
                id="email"
                type="email"
                autoComplete="email"
                disabled={isSubmitting}
                {...register('email')}
                placeholder="ada@example.com"
                className={`w-full bg-[#0c101c] text-white placeholder-slate-500 text-sm rounded-xl pl-10 pr-3.5 py-2.5 border transition-all focus:outline-none ${
                  errors.email
                    ? 'border-rose-500/60 focus:border-rose-500 focus:ring-1 focus:ring-rose-500'
                    : 'border-slate-800 focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500'
                } disabled:opacity-50 disabled:cursor-not-allowed`}
              />
            </div>
            {errors.email && (
              <p className="text-xs text-rose-400 mt-1.5 flex items-center gap-1">
                <span>{errors.email.message}</span>
              </p>
            )}
          </div>

          {/* Password Field */}
          <div>
            <label htmlFor="password" className="block text-xs font-medium text-slate-300 mb-1.5 uppercase tracking-wider">
              Password
            </label>
            <div className="relative">
              <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-500">
                <Lock className="w-4 h-4" />
              </div>
              <input
                id="password"
                type="password"
                autoComplete="new-password"
                disabled={isSubmitting}
                {...register('password')}
                placeholder="At least 8 characters"
                className={`w-full bg-[#0c101c] text-white placeholder-slate-500 text-sm rounded-xl pl-10 pr-3.5 py-2.5 border transition-all focus:outline-none ${
                  errors.password
                    ? 'border-rose-500/60 focus:border-rose-500 focus:ring-1 focus:ring-rose-500'
                    : 'border-slate-800 focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500'
                } disabled:opacity-50 disabled:cursor-not-allowed`}
              />
            </div>
            {errors.password && (
              <p className="text-xs text-rose-400 mt-1.5 flex items-center gap-1">
                <span>{errors.password.message}</span>
              </p>
            )}
          </div>

          {/* Confirm Password Field */}
          <div>
            <label htmlFor="confirmPassword" className="block text-xs font-medium text-slate-300 mb-1.5 uppercase tracking-wider">
              Confirm Password
            </label>
            <div className="relative">
              <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-500">
                <Lock className="w-4 h-4" />
              </div>
              <input
                id="confirmPassword"
                type="password"
                autoComplete="new-password"
                disabled={isSubmitting}
                {...register('confirmPassword')}
                placeholder="Repeat your password"
                className={`w-full bg-[#0c101c] text-white placeholder-slate-500 text-sm rounded-xl pl-10 pr-3.5 py-2.5 border transition-all focus:outline-none ${
                  errors.confirmPassword
                    ? 'border-rose-500/60 focus:border-rose-500 focus:ring-1 focus:ring-rose-500'
                    : 'border-slate-800 focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500'
                } disabled:opacity-50 disabled:cursor-not-allowed`}
              />
            </div>
            {errors.confirmPassword && (
              <p className="text-xs text-rose-400 mt-1.5 flex items-center gap-1">
                <span>{errors.confirmPassword.message}</span>
              </p>
            )}
          </div>

          {/* Submit Button */}
          <button
            type="submit"
            id="register-submit-button"
            disabled={isSubmitting}
            className="w-full mt-2 bg-indigo-600 hover:bg-indigo-500 active:bg-indigo-700 text-white font-medium text-sm py-2.5 px-4 rounded-xl transition-colors flex items-center justify-center gap-2 shadow-lg shadow-indigo-600/20 disabled:opacity-60 disabled:cursor-not-allowed cursor-pointer"
          >
            {isSubmitting ? (
              <div className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" />
            ) : (
              <>
                <span>Create your account</span>
                <ArrowRight className="w-4 h-4" />
              </>
            )}
          </button>
        </form>

        <div className="mt-6 pt-6 border-t border-slate-800/80 text-center">
          <p className="text-sm text-slate-400">
            Already have an account?{' '}
            <Link
              to="/login"
              className="text-indigo-400 hover:text-indigo-300 font-medium transition-colors"
            >
              Sign in
            </Link>
          </p>
        </div>
      </div>
    </div>
  );
};

export default Register;
