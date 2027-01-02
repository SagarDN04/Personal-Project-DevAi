import React, { useState } from 'react'
import { KeyRound, LogIn, LogOut, UserPlus } from 'lucide-react'
import { Modal } from '@/components/ui/Modal'
import { Input } from '@/components/ui/Input'
import { Button } from '@/components/ui/Button'
import { useToast } from '@/components/ui/Toast'
import { useQueryClient } from '@tanstack/react-query'
import { api, clearAuthToken, setAuthToken } from '@/services/apiClient'
import type { UserProfileResponse } from '@/types/api'

interface AuthModalProps {
  isOpen: boolean
  onClose: () => void
  currentUser: UserProfileResponse | null
  onAuthChanged: () => void
}

export const AuthModal: React.FC<AuthModalProps> = ({
  isOpen,
  onClose,
  currentUser,
  onAuthChanged,
}) => {
  const queryClient = useQueryClient()
  const { addToast } = useToast()
  const [tab, setTab] = useState<'login' | 'register'>('login')
  const [email, setEmail] = useState('')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErrorMsg(null)
    setIsSubmitting(true)
    try {
      const res =
        tab === 'register'
          ? await api.register(email.trim(), username.trim(), password)
          : await api.login(email.trim(), password)

      setAuthToken(res.access_token)
      queryClient.clear()
      onAuthChanged()
      addToast({
        title: tab === 'register' ? 'Account Created' : 'Signed In',
        message: `Authenticated as ${res.user.username} (${res.user.email}).`,
        type: 'success',
      })
      onClose()
    } catch (err: any) {
      setErrorMsg(err?.response?.data?.detail || 'Authentication failed.')
    } finally {
      setIsSubmitting(false)
    }
  }

  const handleLogout = () => {
    clearAuthToken()
    queryClient.clear()
    onAuthChanged()
    addToast({
      title: 'Signed Out',
      message: 'Session cleared cleanly.',
      type: 'info',
    })
    onClose()
  }

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title="Account & Workspace Isolation"
      description="Sign in or register to isolate your repositories, plans, executions, and AI history per user."
    >
      {currentUser ? (
        <div className="space-y-4 py-1">
          <div className="p-3.5 rounded-card bg-bg-secondary border border-border space-y-1">
            <div className="text-xs font-semibold text-text-primary">{currentUser.username}</div>
            <div className="text-[11px] text-text-muted font-mono">{currentUser.email}</div>
            <div className="text-[11px] text-text-secondary">
              Organizations: {currentUser.organizations?.length || 0}
            </div>
          </div>
          <div className="flex justify-end space-x-2">
            <Button variant="outline" size="sm" onClick={onClose}>
              Close
            </Button>
            <Button
              variant="danger"
              size="sm"
              onClick={handleLogout}
              leftIcon={<LogOut className="w-3.5 h-3.5" />}
            >
              Sign Out
            </Button>
          </div>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4 py-1">
          <div className="grid grid-cols-2 gap-1.5 p-1 rounded-input bg-bg-secondary border border-border/70">
            <button
              type="button"
              onClick={() => {
                setTab('login')
                setErrorMsg(null)
              }}
              className={
                tab === 'login'
                  ? 'flex items-center justify-center gap-1.5 py-1.5 rounded-[7px] text-xs font-semibold bg-surface text-text-primary border border-accent/40'
                  : 'flex items-center justify-center gap-1.5 py-1.5 rounded-[7px] text-xs font-medium text-text-secondary'
              }
            >
              <LogIn className="w-3.5 h-3.5 text-accent" />
              <span>Sign In</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setTab('register')
                setErrorMsg(null)
              }}
              className={
                tab === 'register'
                  ? 'flex items-center justify-center gap-1.5 py-1.5 rounded-[7px] text-xs font-semibold bg-surface text-text-primary border border-accent/40'
                  : 'flex items-center justify-center gap-1.5 py-1.5 rounded-[7px] text-xs font-medium text-text-secondary'
              }
            >
              <UserPlus className="w-3.5 h-3.5 text-accent" />
              <span>Register</span>
            </button>
          </div>

          <Input
            label="Email"
            type="email"
            required
            placeholder="engineer@company.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />

          {tab === 'register' && (
            <Input
              label="Username"
              required
              placeholder="Senior Engineer"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          )}

          <Input
            label="Password"
            type="password"
            required
            placeholder="Minimum 6 characters"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />

          {errorMsg && (
            <div className="p-2.5 rounded-input bg-status-error/10 border border-status-error/30 text-xs text-status-error">
              {errorMsg}
            </div>
          )}

          <div className="flex justify-end space-x-2 pt-1">
            <Button type="button" variant="outline" size="sm" onClick={onClose}>
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              size="sm"
              isLoading={isSubmitting}
              leftIcon={<KeyRound className="w-3.5 h-3.5" />}
            >
              {tab === 'register' ? 'Create Account' : 'Sign In'}
            </Button>
          </div>
        </form>
      )}
    </Modal>
  )
}
