// CloudFront Function (viewer-request): SPA fallback for app
// routes only. Asset-like paths pass through so a missing object
// returns a true origin 403/404 instead of the HTML shell.
function handler(event) {
  var request = event.request;
  var uri = request.uri;
  if (uri === '/' || uri === '/index.html') return request;
  var last = uri.substring(uri.lastIndexOf('/') + 1);
  var hasExtension = last.indexOf('.') !== -1;
  if (!hasExtension) {
    request.uri = '/index.html';
  }
  return request;
}
