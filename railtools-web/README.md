# RailTools standalone web page

This folder contains only three tools: Fare Calculation, Refund Calculation, and PNR Status.

Run locally with the Python API server and this folder's static server:

```powershell
python live_server.py
python -m http.server 8080 --directory railtools-web
```

Open http://127.0.0.1:8080/.
