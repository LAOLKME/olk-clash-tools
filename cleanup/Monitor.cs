// SPDX-License-Identifier: GPL-3.0-only
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace OlkCleanup
{
    // Only the existing loopback API of the meter is used. Never terminate a Python process.
    internal sealed class Monitor
    {
        private readonly int port;
        private readonly string origin;
        internal Monitor(int port)
        {
            this.port = port;
            origin = "http://127.0.0.1:" + port;
        }

        private string Request(string path, string token)
        {
            var req = (HttpWebRequest)WebRequest.Create(origin + path);
            req.Proxy = null;
            req.AllowAutoRedirect = false;
            req.KeepAlive = false;
            req.Timeout = 2500;
            req.ReadWriteTimeout = 2500;
            if (token != null)
            {
                req.Method = "POST";
                req.Headers["Origin"] = origin;
                req.Headers["X-Meter-Token"] = token;
                req.ContentType = "application/json";
                req.ContentLength = 2;
                req.ServicePoint.Expect100Continue = false;
                using (Stream stream = req.GetRequestStream())
                    stream.Write(new byte[] {123, 125}, 0, 2);
            }
            using (var response = (HttpWebResponse)req.GetResponse())
            {
                if (response.StatusCode != HttpStatusCode.OK || response.ContentLength < 0
                    || response.ContentLength > 4 * 1024 * 1024)
                    throw new IOException(Locale.Get("cleanup.unverified"));
                using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8))
                    return reader.ReadToEnd();
            }
        }

        private Socket Reserve()
        {
            var socket = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp);
            try
            {
                socket.ExclusiveAddressUse = true;
                socket.Bind(new IPEndPoint(IPAddress.Loopback, port));
                return socket;
            }
            catch (SocketException)
            {
                socket.Dispose();
                return null;
            }
        }

        // Reserve (without listening on) the local address while cleaning so that
        // another copy cannot launch and recreate a database in the middle of cleanup.
        internal Socket StopAndReserve()
        {
            var held = Reserve();
            if (held != null) return held;
            string unknown = Locale.Get("cleanup.unknown");
            try
            {
                if (!Request("/", null).Contains("name=\"application-name\" content=\"clash-tools-local-meter\""))
                    throw new IOException(unknown);
                var serializer = new JavaScriptSerializer();
                var status = serializer.Deserialize<Dictionary<string,object>>(Request("/api/status", null));
                if (status == null || !status.ContainsKey("token") || !status.ContainsKey("liveNodes")
                    || !status.ContainsKey("timeline") || !status.ContainsKey("days"))
                    throw new IOException(unknown);
                string token = status["token"] as string;
                if (String.IsNullOrEmpty(token)) throw new IOException(unknown);
                var reply = serializer.Deserialize<Dictionary<string,object>>(Request("/api/quit", token));
                if (!reply.ContainsKey("ok") || !true.Equals(reply["ok"])) throw new IOException(unknown);
            }
            catch (WebException) { throw new IOException(unknown); }
            for (int i = 0; i < 60; i++)
            {
                Thread.Sleep(150);
                held = Reserve();
                if (held != null)
                {
                    // Older releases closed the server before their last SQLite flush.
                    Thread.Sleep(400);
                    return held;
                }
            }
            throw new IOException(Locale.Get("cleanup.running"));
        }
    }
}
