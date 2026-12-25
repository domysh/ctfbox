package log

import (
	"os"

	"github.com/op/go-logging"
)

// Colours of the checker outcomes.
const (
	END      = "\033[0m"
	RED      = "\033[31m"
	GREEN    = "\033[32m"
	PURPLE   = "\033[35m"
	HIGH_RED = "\033[91m"
)

var logger = logging.MustGetLogger("logger")

func init() {
	format := logging.MustStringFormatter(
		`%{time:15:04:05.000} %{level:.8s} ▶ %{message}`,
	)
	logging.SetBackend(logging.NewBackendFormatter(logging.NewLogBackend(os.Stderr, "", 0), format))
	SetDebug(false)
}

// SetDebug also shows the debug messages, which are off by default.
func SetDebug(enabled bool) {
	level := logging.INFO
	if enabled {
		level = logging.DEBUG
	}
	logging.SetLevel(level, "")
}

func Debugf(format string, args ...interface{})    { logger.Debugf(format, args...) }
func Infof(format string, args ...interface{})     { logger.Infof(format, args...) }
func Noticef(format string, args ...interface{})   { logger.Noticef(format, args...) }
func Warningf(format string, args ...interface{})  { logger.Warningf(format, args...) }
func Errorf(format string, args ...interface{})    { logger.Errorf(format, args...) }
func Criticalf(format string, args ...interface{}) { logger.Criticalf(format, args...) }
func Fatal(args ...interface{})                    { logger.Fatal(args...) }
func Fatalf(format string, args ...interface{})    { logger.Fatalf(format, args...) }
func Panicf(format string, args ...interface{})    { logger.Panicf(format, args...) }
