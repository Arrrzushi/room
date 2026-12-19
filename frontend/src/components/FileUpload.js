import React, { useCallback, useEffect, useState } from 'react';
import { useDropzone } from 'react-dropzone';
import {
  Box,
  Typography,
  Paper,
  List,
  ListItem,
  ListItemText,
  ListItemIcon,
  IconButton,
  Chip,
  Alert,
  CircularProgress,
} from '@mui/material';
import {
  CloudUpload as CloudUploadIcon,
  Description as DescriptionIcon,
  Delete as DeleteIcon,
  CheckCircle as CheckCircleIcon,
  Error as ErrorIcon,
} from '@mui/icons-material';
import { styled } from '@mui/material/styles';
import { MAX_FILE_SIZE, listDocuments, removeDocument, uploadDocument } from '../api';

const UploadContainer = styled(Paper)(({ theme }) => ({
  padding: theme.spacing(4),
  background: '#242424',
  border: '2px dashed #374151',
  borderRadius: '12px',
  textAlign: 'center',
  transition: 'all 0.3s ease',
  cursor: 'pointer',
  height: '224px',
  display: 'flex',
  flexDirection: 'column',
  justifyContent: 'center',
  alignItems: 'center',
  '&:hover': {
    borderColor: '#6B7280',
    background: '#1F1F1F',
  },
  '&.drag-active': {
    borderColor: '#9CA3AF',
    background: '#1F1F1F',
  },
}));

const UploadIcon = styled(CloudUploadIcon)(({ theme }) => ({
  fontSize: '3rem',
  color: '#6B7280',
  marginBottom: theme.spacing(2),
}));

const FileList = styled(Paper)(({ theme }) => ({
  marginTop: theme.spacing(3),
  background: '#242424',
  border: '1px solid #374151',
  borderRadius: '12px',
  overflow: 'hidden',
}));

// Only used to tell rows apart. Files the server has taken use the server's id.
const localId = () => `local-${Date.now()}-${Math.random()}`;

const typeFromName = (name) => {
  const ending = name.toLowerCase().split('.').pop();
  if (ending === 'pdf') return 'application/pdf';
  return ending.startsWith('doc') ? 'application/msword' : 'text/plain';
};

const FileUpload = ({ onFilesUploaded }) => {
  const [uploadedFiles, setUploadedFiles] = useState([]);
  const [uploading, setUploading] = useState(false);
  const [removeError, setRemoveError] = useState(null);

  // After a reload the server still has this tab's documents, so show them again.
  useEffect(() => {
    let live = true;
    listDocuments()
      .then((documents) => {
        if (!live) return;
        const known = documents.map((d) => ({ id: d.id, name: d.name, size: d.size, type: typeFromName(d.name), status: 'success' }));
        setUploadedFiles(prev => [...known.filter(k => !prev.some(f => f.id === k.id)), ...prev]);
      })
      .catch(() => {}); // The first upload will say what is wrong.
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    onFilesUploaded(uploadedFiles.filter(f => f.status === 'success'));
  }, [uploadedFiles, onFilesUploaded]);

  const onDrop = useCallback(async (acceptedFiles, rejections) => {
    if (acceptedFiles.length === 0 && rejections.length === 0) return;

    setUploading(true);
    const newFiles = rejections.map(({ file }) => ({
      id: localId(),
      name: file.name,
      size: file.size,
      type: file.type,
      status: 'error',
      message: 'This is not a PDF, TXT, DOC or DOCX file.',
    }));

    for (const file of acceptedFiles) {
      try {
        if (file.size > MAX_FILE_SIZE) {
          throw new Error('This file is over 4 MB, which is the most NEXUS can take.');
        }
        const result = await uploadDocument(file);
        newFiles.push({
          id: result.id,
          name: file.name,
          size: file.size,
          type: file.type,
          status: 'success',
          message: result.message,
        });
      } catch (error) {
        newFiles.push({
          id: localId(),
          name: file.name,
          size: file.size,
          type: file.type,
          status: 'error',
          message: error.message,
        });
      }
    }

    setUploadedFiles(prev => [...prev, ...newFiles]);
    setUploading(false);
  }, []);

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    accept: {
      'application/pdf': ['.pdf'],
      'text/plain': ['.txt'],
      'application/msword': ['.doc'],
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document': ['.docx'],
    },
    multiple: true,
  });

  const removeFile = async (file) => {
    setRemoveError(null);
    if (file.status === 'success') {
      try {
        await removeDocument(file.id);
      } catch (error) {
        setRemoveError(`${file.name} was not removed. ${error.message}`);
        return;
      }
    }
    setUploadedFiles(prev => prev.filter(f => f.id !== file.id));
  };

  const getFileIcon = (fileType) => {
    if (fileType.includes('pdf')) return <DescriptionIcon sx={{ color: '#EF4444' }} />;
    if (fileType.includes('word') || fileType.includes('document')) return <DescriptionIcon sx={{ color: '#3B82F6' }} />;
    return <DescriptionIcon sx={{ color: '#10B981' }} />;
  };

  const getStatusIcon = (status) => {
    switch (status) {
      case 'success':
        return <CheckCircleIcon sx={{ color: '#10B981' }} />;
      case 'error':
        return <ErrorIcon sx={{ color: '#EF4444' }} />;
      default:
        return <CircularProgress size={20} sx={{ color: '#6B7280' }} />;
    }
  };

  const formatFileSize = (bytes) => {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
  };

  return (
    <Box>
      <UploadContainer
        {...getRootProps()}
        className={isDragActive ? 'drag-active' : ''}
        sx={{ opacity: uploading ? 0.7 : 1 }}
      >
        <input {...getInputProps()} />
        <UploadIcon />
        <Typography variant="h6" sx={{ color: '#6B7280', mb: 1, fontWeight: 500 }}>
          {isDragActive ? 'Drop files here' : 'Drop Files Here'}
        </Typography>
        <Typography variant="body2" sx={{ color: '#9CA3AF', fontSize: '0.875rem' }}>
          Supported formats: PDF, TXT, DOC, DOCX
        </Typography>
        
        {uploading && (
          <Box sx={{ mt: 2, display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 1 }}>
            <CircularProgress size={20} sx={{ color: '#6B7280' }} />
            <Typography variant="body2" sx={{ color: '#9CA3AF', fontSize: '0.875rem' }}>
              Processing...
            </Typography>
          </Box>
        )}
      </UploadContainer>

      {uploadedFiles.length > 0 && (
        <FileList>
          <Box sx={{ p: 2, background: '#1F1F1F', borderBottom: '1px solid #374151' }}>
            <Typography variant="h6" sx={{ color: 'white', fontWeight: 600 }}>
              Uploaded Documents
            </Typography>
            <Typography variant="body2" sx={{ color: '#9CA3AF', mt: 0.5, fontSize: '0.875rem' }}>
              {uploadedFiles.filter(f => f.status === 'success').length} document(s) ready for analysis
            </Typography>
          </Box>
          
          <List>
            {uploadedFiles.map((file, index) => (
              <ListItem
                key={file.id}
                sx={{
                  borderBottom: index < uploadedFiles.length - 1 ? '1px solid #374151' : 'none',
                  '&:hover': {
                    background: '#1F1F1F',
                  },
                }}
                secondaryAction={
                  <IconButton
                    edge="end"
                    onClick={() => removeFile(file)}
                    sx={{ color: '#6B7280' }}
                  >
                    <DeleteIcon />
                  </IconButton>
                }
              >
                <ListItemIcon>
                  {getFileIcon(file.type)}
                </ListItemIcon>
                <ListItemText
                  primary={
                    <Typography variant="body1" sx={{ color: 'white', fontWeight: 500 }}>
                      {file.name}
                    </Typography>
                  }
                  secondary={
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 0.5 }}>
                      <Typography variant="caption" sx={{ color: '#9CA3AF' }}>
                        {formatFileSize(file.size)}
                      </Typography>
                      <Chip
                        label={file.status === 'success' ? 'Ready' : 'Failed'}
                        size="small"
                        icon={getStatusIcon(file.status)}
                        sx={{
                          background: file.status === 'success' 
                            ? '#10B981' 
                            : '#EF4444',
                          color: 'white',
                          fontWeight: 500,
                          fontSize: '0.7rem',
                        }}
                      />
                    </Box>
                  }
                />
              </ListItem>
            ))}
          </List>
        </FileList>
      )}

      {(removeError || uploadedFiles.some(f => f.status === 'error')) && (
        <Alert 
          severity="error" 
          sx={{ 
            mt: 2,
            background: '#1F1F1F',
            border: '1px solid #EF4444',
            color: '#FCA5A5',
            '& .MuiAlert-icon': {
              color: '#EF4444',
            },
          }}
        >
          {removeError && <Box>{removeError}</Box>}
          {uploadedFiles.filter(f => f.status === 'error').map(f => (
            <Box key={f.id}>{f.name}: {f.message}</Box>
          ))}
        </Alert>
      )}
    </Box>
  );
};

export default FileUpload;


