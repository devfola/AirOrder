// OffCKB 0.5.0 prints a localhost URL for its CKB proxy but omits the bind
// host in Server.listen. Restrict that one listener in the local manager.
const net = require("node:net");
const listen = net.Server.prototype.listen;
net.Server.prototype.listen = function (...args) {
  if (args[0] === 28114 && typeof args[1] === "function") {
    args.splice(1, 0, "127.0.0.1");
  }
  return listen.apply(this, args);
};
