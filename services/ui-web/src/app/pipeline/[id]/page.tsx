'use client';

import { useEffect, useState } from 'react';
import { useRouter, useParams } from 'next/navigation';

interface PipelineStatus {
  pipeline_id: string;
  status: 'queued' | 'processing' | 'completed' | 'failed' | 'partial';
  analysis_id?: string;
  curriculum_id?: string;
  lesson_set_id?: string;
  quiz_set_id?: string;
  training_package_id?: string;
  error_message?: string;
}

interface AnalysisStatus {
  id: string;
  status: string;
  agents_used?: string[];
  input_tokens?: number;
  output_tokens?: number;
  error_message?: string;
}

export default function PipelineStatusPage() {
  const router = useRouter();
  const params = useParams();
  const documentId = params.id as string;
  
  const [pipeline, setPipeline] = useState<PipelineStatus | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [usingSSE, setUsingSSE] = useState(false);

  useEffect(() => {
    const token = localStorage.getItem('access_token');
    if (!token) {
      router.push('/login');
      return;
    }

    startPipeline();
  }, [documentId, router]);

  useEffect(() => {
    if (!pipeline?.analysis_id) return;
    if (analysis?.status === 'completed' || analysis?.status === 'failed' || analysis?.status === 'partial') return;

    connectSSE(pipeline.analysis_id);
  }, [pipeline?.analysis_id]);

async function startPipeline() {
    try {
      const token = localStorage.getItem('access_token');
      
      const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL || ''}/pipeline/ingest-and-generate`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          document_id: documentId,
          target_audience: 'general',
          duration_hours: 4,
        }),
      });

      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.detail || 'Failed to start pipeline');
      }

      const data = await res.json();
      setPipeline(data);
      await fetchAnalysis(data.analysis_id, token!);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to start pipeline');
    } finally {
      setLoading(false);
    }
  }

  function connectSSE(analysisId: string) {
    if (usingSSE) return;
    
    const token = localStorage.getItem('access_token');
    if (!token) return;

    setUsingSSE(true);
    const eventSource = new EventSource(
      `${process.env.NEXT_PUBLIC_API_URL || ''}/api/v1/analysis/analyses/${analysisId}/stream`,
      {
        headers: {
          Authorization: `Bearer ${token}`,
        },
      } as any
    );

    eventSource.addEventListener('status', (event) => {
      const data = JSON.parse(event.data);
      setAnalysis(data);
      
      if (data.status === 'completed' || data.status === 'failed' || data.status === 'partial') {
        setPipeline(p => p ? { ...p, status: data.status as any, error_message: data.error_message } : null);
        eventSource.close();
      }
    });

    eventSource.addEventListener('complete', () => {
      eventSource.close();
    });

    eventSource.addEventListener('error', (event) => {
      const data = JSON.parse(event.data);
      console.error('SSE error:', data);
      eventSource.close();
      setUsingSSE(false);
    });

    eventSource.onerror = () => {
      console.error('SSE connection error, falling back to polling');
      eventSource.close();
      setUsingSSE(false);
    };
  }

  async function pollStatus() {
    if (!pipeline?.analysis_id) return;

    try {
      const token = localStorage.getItem('access_token');
      await fetchAnalysis(pipeline.analysis_id, token!);
    } catch (err) {
      console.error('Polling failed:', err);
    }
  }

      const data = await res.json();
      setPipeline(data);
      await new Promise(r => setTimeout(r, 2000));
      await fetchAnalysis(data.analysis_id, token!);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to start pipeline');
    } finally {
      setLoading(false);
    }
  }

  async function pollStatus() {
    if (!pipeline?.analysis_id) return;

    try {
      const token = localStorage.getItem('access_token');
      await fetchAnalysis(pipeline.analysis_id, token!);
    } catch (err) {
      console.error('Polling failed:', err);
    }
  }

  async function fetchAnalysis(analysisId: string, token: string) {
    try {
      const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL || ''}/api/v1/analysis/analyses/${analysisId}`, {
        headers: {
          Authorization: `Bearer ${token}`,
        },
      });

      if (res.ok) {
        const data: AnalysisStatus = await res.json();
        setAnalysis(data);
        
        if (data.status === 'completed' || data.status === 'failed' || data.status === 'partial') {
          setPipeline(p => p ? { ...p, status: data.status as any, error_message: data.error_message } : null);
        }
      }
    } catch (err) {
      console.error('Failed to fetch analysis:', err);
    }
  }

  if (loading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <div className="text-center">
          <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-600 mx-auto mb-4"></div>
          <p className="text-gray-600">Starting pipeline...</p>
        </div>
      </div>
    );
  }

  if (error && !pipeline) {
    return (
      <div className="min-h-screen bg-gray-50">
        <header className="bg-white border-b border-gray-200 px-6 py-4">
          <h1 className="text-xl font-bold text-gray-900">TrueTraining</h1>
        </header>
        <main className="max-w-2xl mx-auto px-6 py-8">
          <div className="bg-red-50 border border-red-200 rounded-lg p-6">
            <h2 className="text-lg font-semibold text-red-900 mb-2">Pipeline Failed</h2>
            <p className="text-red-700">{error}</p>
            <button
              onClick={() => router.push('/dashboard')}
              className="mt-4 bg-red-600 hover:bg-red-700 text-white font-semibold px-4 py-2 rounded-lg"
            >
              Back to Dashboard
            </button>
          </div>
        </main>
      </div>
    );
  }

  const getStatusColor = (status: string) => {
    switch (status) {
      case 'completed': return 'text-green-600 bg-green-50 border-green-200';
      case 'failed': return 'text-red-600 bg-red-50 border-red-200';
      case 'partial': return 'text-yellow-600 bg-yellow-50 border-yellow-200';
      default: return 'text-blue-600 bg-blue-50 border-blue-200';
    }
  };

  const getStatusIcon = (status: string) => {
    switch (status) {
      case 'completed': return '✓';
      case 'failed': return '✗';
      case 'partial': return '!';
      default: return '○';
    }
  };

  return (
    <div className="min-h-screen bg-gray-50">
      <header className="bg-white border-b border-gray-200 px-6 py-4">
        <div className="flex items-center justify-between">
          <h1 className="text-xl font-bold text-gray-900">TrueTraining</h1>
          <button
            onClick={() => router.push('/dashboard')}
            className="text-sm text-gray-600 hover:text-gray-900"
          >
            ← Back to Dashboard
          </button>
        </div>
      </header>

      <main className="max-w-4xl mx-auto px-6 py-8">
        <div className="mb-8">
          <h2 className="text-2xl font-semibold text-gray-900 mb-2">Pipeline Status</h2>
<p className="text-gray-500">
            Document ID: {documentId}
          </p>
          {usingSSE ? (
            <p className="text-sm text-green-600 mt-2 flex items-center">
              <span className="inline-block w-2 h-2 bg-green-500 rounded-full mr-2 animate-pulse"></span>
              Live updates connected
            </p>
          ) : pipeline?.status !== 'completed' ? (
            <p className="text-sm text-gray-500 mt-2">
              Polling for updates...
            </p>
          ) : null}
        </div>

        {pipeline?.error_message && (
          <div className="mb-6 p-4 bg-red-50 border border-red-200 text-red-700 rounded-lg">
            {pipeline.error_message}
          </div>
        )}

        {!usingSSE && pipeline?.status !== 'completed' && (
          <div className="mb-6 p-4 bg-yellow-50 border border-yellow-200 text-yellow-700 rounded-lg">
            <p className="font-semibold">Note:</p>
            <p className="text-sm mt-1">
              Using polling fallback. For real-time updates, ensure your browser supports Server-Sent Events (SSE).
            </p>
          </div>
        )}

        <div className="bg-white rounded-xl border border-gray-200 p-6 mb-6">
          <h3 className="text-lg font-semibold text-gray-900 mb-4">Overall Status</h3>
          <div className={`inline-flex items-center px-4 py-2 rounded-lg border ${getStatusColor(pipeline?.status || 'processing')}`}>
            <span className="text-2xl mr-2">{getStatusIcon(pipeline?.status || 'processing')}</span>
            <span className="font-semibold capitalize">{pipeline?.status || 'processing'}</span>
          </div>
          {pollCount >= MAX_POLLS && pipeline?.status !== 'completed' && (
            <p className="text-sm text-gray-500 mt-4">
              Stopped polling after {MAX_POLLS} attempts. The pipeline may still be processing.
            </p>
          )}
        </div>

        <div className="bg-white rounded-xl border border-gray-200 p-6 mb-6">
          <h3 className="text-lg font-semibold text-gray-900 mb-4">Pipeline Progress</h3>
          <div className="space-y-4">
            <Step status={pipeline?.analysis_id ? 'completed' : 'pending'} label="1. Document Ingestion" />
            <Step status={analysis?.status || 'pending'} label="2. AI Analysis" detail={analysis?.agents_used?.length ? `${analysis.agents_used.length} agents used` : undefined} />
            <Step status={pipeline?.curriculum_id ? 'completed' : 'pending'} label="3. Curriculum Generation" />
            <Step status={pipeline?.lesson_set_id ? 'completed' : 'pending'} label="4. Lesson Creation" />
            <Step status={pipeline?.quiz_set_id ? 'completed' : 'pending'} label="5. Quiz Generation" />
            <Step status={pipeline?.training_package_id ? 'completed' : 'pending'} label="6. Package Assembly" />
          </div>
        </div>

        {analysis && (
          <div className="bg-white rounded-xl border border-gray-200 p-6">
            <h3 className="text-lg font-semibold text-gray-900 mb-4">Analysis Details</h3>
            <div className="grid grid-cols-2 gap-4">
              <div>
                <p className="text-sm text-gray-500">Status</p>
                <p className="font-medium capitalize">{analysis.status}</p>
              </div>
              {analysis.agents_used && (
                <div>
                  <p className="text-sm text-gray-500">Agents Used</p>
                  <p className="font-medium">{analysis.agents_used.join(', ')}</p>
                </div>
              )}
              {analysis.input_tokens !== undefined && (
                <>
                  <div>
                    <p className="text-sm text-gray-500">Input Tokens</p>
                    <p className="font-medium">{analysis.input_tokens.toLocaleString()}</p>
                  </div>
                  <div>
                    <p className="text-sm text-gray-500">Output Tokens</p>
                    <p className="font-medium">{analysis.output_tokens?.toLocaleString() || 0}</p>
                  </div>
                </>
              )}
            </div>
          </div>
        )}

        {pipeline?.status === 'completed' && pipeline.training_package_id && (
          <div className="mt-6 bg-green-50 border border-green-200 rounded-lg p-6">
            <h3 className="text-lg font-semibold text-green-900 mb-2">✓ Pipeline Completed!</h3>
            <p className="text-green-700 mb-4">
              Your training package is ready for download.
            </p>
            <a
              href={`${process.env.NEXT_PUBLIC_API_URL || ''}/api/v1/renderer/packages/${pipeline.training_package_id}/download`}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-block bg-green-600 hover:bg-green-700 text-white font-semibold px-6 py-2.5 rounded-lg transition-colors"
            >
              Download Training Package
            </a>
          </div>
        )}
      </main>
    </div>
  );
}

function Step({ status, label, detail }: { status: string; label: string; detail?: string }) {
  const isCompleted = status === 'completed';
  const isPending = status === 'pending' || !status;
  const isProcessing = !isCompleted && !isPending;
  const isFailed = status === 'failed';

  return (
    <div className={`flex items-center p-3 rounded-lg border ${
      isFailed ? 'border-red-200 bg-red-50' :
      isCompleted ? 'border-green-200 bg-green-50' :
      isProcessing ? 'border-blue-200 bg-blue-50' :
      'border-gray-200 bg-gray-50'
    }`}>
      <div className={`w-6 h-6 rounded-full flex items-center justify-center mr-3 ${
        isFailed ? 'bg-red-500 text-white' :
        isCompleted ? 'bg-green-500 text-white' :
        isProcessing ? 'bg-blue-500 text-white animate-pulse' :
        'bg-gray-300 text-gray-600'
      }`}>
        {isFailed ? '!' : isCompleted ? '✓' : isProcessing ? '○' : '○'}
      </div>
      <div className="flex-1">
        <p className={`font-medium ${
          isFailed ? 'text-red-900' :
          isCompleted ? 'text-green-900' :
          isProcessing ? 'text-blue-900' :
          'text-gray-700'
        }`}>
          {label}
        </p>
        {detail && <p className="text-sm text-gray-500">{detail}</p>}
      </div>
      <span className={`text-sm font-medium ${
        isFailed ? 'text-red-600' :
        isCompleted ? 'text-green-600' :
        isProcessing ? 'text-blue-600' :
        'text-gray-400'
      }`}>
        {isFailed ? 'Failed' : isCompleted ? 'Done' : isProcessing ? 'In Progress' : 'Pending'}
      </span>
    </div>
  );
}