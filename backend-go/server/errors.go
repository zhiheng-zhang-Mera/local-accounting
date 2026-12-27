package main

import (
	"encoding/json"
	"fmt"
	"net/http"
)

type APIError struct {
	Code       string `json:"code"`
	Message    string `json:"message"`
	Details    any    `json:"details,omitempty"`
	HTTPStatus int    `json:"-"`
}

func (e *APIError) Error() string { return e.Message }

func apiErr(code, format string, args ...any) *APIError {
	return &APIError{Code: code, Message: fmt.Sprintf(format, args...), HTTPStatus: 422}
}

func apiErrStatus(status int, code, format string, args ...any) *APIError {
	return &APIError{Code: code, Message: fmt.Sprintf(format, args...), HTTPStatus: status}
}

func writeJSON(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(value)
}

func writeAPIError(w http.ResponseWriter, err error) {
	if err == nil {
		return
	}
	if typed, ok := err.(*APIError); ok {
		status := typed.HTTPStatus
		if status == 0 {
			status = 422
		}
		payload := map[string]any{"error": map[string]any{"code": typed.Code, "message": typed.Message}}
		if typed.Details != nil {
			payload["error"].(map[string]any)["details"] = typed.Details
		}
		writeJSON(w, status, payload)
		return
	}
	writeJSON(w, http.StatusInternalServerError, map[string]any{
		"error": map[string]any{"code": "INTERNAL_ERROR", "message": err.Error()},
	})
}
