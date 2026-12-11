FROM golang:1.23-alpine
WORKDIR /src
COPY go.mod *.go ./
RUN go mod tidy && go test ./... && go build -o /generator .
ENTRYPOINT ["/generator"]
